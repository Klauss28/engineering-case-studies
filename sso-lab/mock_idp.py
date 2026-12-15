"""A small identity provider for the lab. It only listens on 127.0.0.1.

It implements just enough OpenID Connect to break in realistic ways:
authorization code + PKCE, refresh token rotation, token exchange and key rotation.
NOT for production: there is no login page, the "user" is always signed in.
"""
import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class MockIdp:
    def __init__(self):
        self.apps = {}              # client_id -> settings
        self.codes = {}             # one-time authorization codes
        self.refresh = {}           # live refresh tokens
        self.opaque = {}            # live opaque access tokens
        self.keys = {}              # kid -> private key
        self.rotate_key()
        idp = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_GET(self): idp.get(self)
            def do_POST(self): idp.post(self)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def rotate_key(self):
        """Start signing with a new key and stop publishing the old one."""
        self.kid = "key-" + secrets.token_hex(3)
        self.keys = {self.kid: rsa.generate_private_key(public_exponent=65537, key_size=2048)}

    def register(self, client_id, **settings):
        app = {"secret": secrets.token_urlsafe(16), "redirect_uri": None, "send_code_to": None,
               "grants": {"authorization_code", "refresh_token"}, "access_token_format": "jwt",
               "audience": client_id}
        app.update(settings)
        self.apps[client_id] = app
        return app

    def sign(self, claims):
        head = b64(json.dumps({"alg": "RS256", "typ": "JWT", "kid": self.kid}).encode())
        body = b64(json.dumps(claims).encode())
        sig = self.keys[self.kid].sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{b64(sig)}"

    # ---------------------------------------------------------------- HTTP

    @staticmethod
    def reply(h, status, body):
        data = json.dumps(body).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def get(self, h):
        url = urlparse(h.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/jwks":
            keys = []
            for kid, key in self.keys.items():
                n = key.public_key().public_numbers()
                keys.append({"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid,
                             "n": b64(n.n.to_bytes((n.n.bit_length() + 7) // 8, "big")),
                             "e": b64(n.e.to_bytes(3, "big"))})
            return self.reply(h, 200, {"keys": keys})
        if url.path == "/authorize":
            app = self.apps.get(q.get("client_id"))
            if not app:
                return self.reply(h, 400, {"error": "unauthorized_client"})
            if q.get("redirect_uri") != app["redirect_uri"]:      # exact match, as the standard requires
                return self.reply(h, 400, {"error": "invalid_request",
                                           "error_description": "redirect_uri is not registered for this application"})
            code = secrets.token_urlsafe(16)
            self.codes[code] = q
            target = app["send_code_to"] or q["redirect_uri"]
            h.send_response(302)
            h.send_header("Location", target + "?" + urlencode({"code": code, "state": q.get("state", "")}))
            h.send_header("Content-Length", "0")
            return h.end_headers()
        self.reply(h, 404, {"error": "not_found"})

    def post(self, h):
        f = {k: v[0] for k, v in parse_qs(h.rfile.read(int(h.headers["Content-Length"])).decode()).items()}
        app = self.apps.get(f.get("client_id"))
        if not app or not secrets.compare_digest(f.get("client_secret", ""), app["secret"]):
            return self.reply(h, 401, {"error": "invalid_client"})
        grant = f.get("grant_type", "")
        short = "token_exchange" if grant.endswith(":token-exchange") else grant
        if short not in app["grants"]:
            return self.reply(h, 400, {"error": "unauthorized_client",
                                       "error_description": f"grant type {short} is not enabled for this application"})
        if short == "authorization_code":
            req = self.codes.pop(f.get("code"), None)             # a code works once
            proof = b64(hashlib.sha256(f.get("code_verifier", "").encode()).digest())
            if not req or req["client_id"] != f["client_id"] or req.get("code_challenge") != proof:
                return self.reply(h, 400, {"error": "invalid_grant"})
            return self.reply(h, 200, self.tokens(f["client_id"], app, req.get("nonce")))
        if short == "refresh_token":
            if self.refresh.pop(f.get("refresh_token"), None) != f["client_id"]:   # rotation: old token dies here
                return self.reply(h, 400, {"error": "invalid_grant",
                                           "error_description": "refresh token is unknown or already used"})
            return self.reply(h, 200, self.tokens(f["client_id"], app, None))
        if short == "token_exchange":
            if f.get("subject_token") not in self.opaque:
                # Deliberately unhelpful, like the real provider in this case
                return self.reply(h, 401, {"error": "invalid_client",
                                           "error_description": "Missing session for token."})
            return self.reply(h, 200, {"access_token": "assertion-for-second-app", "token_type": "Bearer"})

    def tokens(self, client_id, app, nonce):
        now = int(time.time())
        claims = {"iss": self.url, "sub": "user-1", "aud": app["audience"], "iat": now, "exp": now + 300}
        if app["access_token_format"] == "opaque":
            access = secrets.token_urlsafe(24)
            self.opaque[access] = client_id
        else:
            access = self.sign({**claims, "scope": "api"})
        refresh = secrets.token_urlsafe(24)
        self.refresh[refresh] = client_id
        return {"access_token": access, "token_type": "Bearer", "expires_in": 300,
                "refresh_token": refresh, "id_token": self.sign({**claims, "nonce": nonce})}
