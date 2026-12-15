"""A small OpenID Connect client that checks everything it receives."""
import base64
import hashlib
import json
import queue
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa


class LoginError(Exception):
    pass


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def http(url, form=None):
    data = urlencode(form).encode() if form else None
    try:
        with urllib.request.urlopen(url, data, timeout=5) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = json.loads(e.read() or b"{}")
        text = body.get("error", "error")
        if body.get("error_description"):
            text += ": " + body["error_description"]
        raise LoginError(f"HTTP {e.code} {text}") from None


class Listener:
    """A local web address that waits for the browser to come back with a code."""
    def __init__(self, path="/callback"):
        self.received = queue.Queue()
        box = self.received

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self):
                box.put({k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()})
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}{path}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class OidcClient:
    LEEWAY = 60     # seconds of clock difference we accept

    def __init__(self, idp_url, client_id, secret, listener, redirect_uri=None,
                 clock=time.time, refetch_keys=True, save_rotated=True):
        self.idp, self.client_id, self.secret = idp_url, client_id, secret
        self.listener = listener
        self.redirect_uri = redirect_uri or listener.url
        self.clock, self.refetch_keys, self.save_rotated = clock, refetch_keys, save_rotated
        self.jwks = None
        self.tokens = {}

    def login(self, wait=1.0):
        verifier, state, nonce = (secrets.token_urlsafe(32) for _ in range(3))
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        http(self.idp + "/authorize?" + urlencode({       # plays the part of the browser
            "response_type": "code", "client_id": self.client_id, "redirect_uri": self.redirect_uri,
            "scope": "openid", "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256"}))
        try:
            back = self.listener.received.get(timeout=wait)
        except queue.Empty:
            raise LoginError("timeout: login finished in the browser, but no code arrived at " + self.redirect_uri) from None
        if not secrets.compare_digest(back.get("state", ""), state):
            raise LoginError("state does not match: this answer belongs to another login")
        tokens = self.token({"grant_type": "authorization_code", "code": back["code"],
                             "redirect_uri": self.redirect_uri, "code_verifier": verifier})
        claims = self.validate(tokens["id_token"])
        if claims.get("nonce") != nonce:
            raise LoginError("nonce does not match: this ID token belongs to another login")
        self.tokens = tokens
        return claims

    def token(self, form):
        return http(self.idp + "/token", {**form, "client_id": self.client_id, "client_secret": self.secret})

    def refresh(self):
        new = self.token({"grant_type": "refresh_token", "refresh_token": self.tokens["refresh_token"]})
        if not self.save_rotated:                          # the bug: keeps the old, now dead, refresh token
            new["refresh_token"] = self.tokens["refresh_token"]
        self.tokens = new

    def exchange(self):
        return self.token({"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                           "subject_token": self.tokens["access_token"]})

    def validate(self, jwt):
        try:
            head64, body64, sig64 = jwt.split(".")
            head, claims = json.loads(unb64(head64)), json.loads(unb64(body64))
        except ValueError:
            raise LoginError("not a valid JWT") from None
        if head.get("alg") != "RS256":                     # never let the token choose how it is checked
            raise LoginError(f"algorithm {head.get('alg')!r} is not allowed")
        try:
            self.key(head.get("kid")).verify(unb64(sig64), f"{head64}.{body64}".encode(),
                                             padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            raise LoginError("signature is wrong: the token was changed or signed by someone else") from None
        if claims.get("iss") != self.idp:
            raise LoginError(f"wrong issuer {claims.get('iss')!r}")
        aud = claims.get("aud")
        if self.client_id not in (aud if isinstance(aud, list) else [aud]):
            raise LoginError(f"wrong audience: token is for {aud!r}, we are {self.client_id!r}")
        late = self.clock() - claims.get("exp", 0)
        if late > self.LEEWAY:
            raise LoginError(f"token expired {late:.0f} s ago by this computer's clock")
        if claims.get("iat", 0) - self.clock() > self.LEEWAY:
            raise LoginError("token was issued in the future by this computer's clock")
        return claims

    def key(self, kid):
        for attempt in range(2):
            if self.jwks is None or attempt:
                self.jwks = http(self.idp + "/jwks")["keys"]
            for k in self.jwks:
                if k["kid"] == kid:
                    n, e = (int.from_bytes(unb64(k[x]), "big") for x in ("n", "e"))
                    return rsa.RSAPublicNumbers(e, n).public_key()
            if not self.refetch_keys:
                break
        raise LoginError(f"unknown signing key {kid!r}: not in the cached key list")
