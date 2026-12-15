"""Breaks single sign-on in eight ways, shows the symptom, applies the fix and tries again.

Run: python lab.py
"""
import base64
import json
import sys
import time

from mock_idp import MockIdp
from oidc_client import Listener, LoginError, OidcClient

failures = 0


def step(label, action, expect=None):
    """Run one attempt. expect=None means it must work, otherwise the error must contain the text."""
    global failures
    try:
        action()
        result, good = "works", expect is None
    except LoginError as e:
        result, good = str(e), expect is not None and expect in str(e)
    failures += not good
    print(f"   {label:<7} {result}{'' if good else '   <-- UNEXPECTED'}")


def title(number, text):
    print(f"\n{number}. {text}")


idp, app = MockIdp(), Listener()
ID = "reporting-app"


def client(**options):
    settings = options.pop("settings", {})
    reg = idp.register(ID, redirect_uri=app.url, **settings)
    return OidcClient(idp.url, ID, reg["secret"], app, **options)


title(0, "Healthy login (authorization code + PKCE)")
step("result", client().login)

title(1, "Redirect address differs by one character")
step("broken", client(redirect_uri=app.url + "/").login, "redirect_uri is not registered")
step("fixed", client().login)

title(2, "Login succeeds, but the code goes to another application")
other = Listener("/saml/acs")
step("broken", client(settings={"send_code_to": other.url}).login, "timeout")
print(f"           the other application received: {sorted(other.received.get(timeout=1))}")
step("fixed", client().login)

title(3, "Token is meant for a different application")
step("broken", client(settings={"audience": "some-other-app"}).login, "wrong audience")
step("fixed", client().login)

title(4, "The client computer's clock is 10 minutes fast")
step("broken", client(clock=lambda: time.time() + 600).login, "expired")
step("fixed", client().login)

title(5, "The provider changed its signing key")
for label, refetch, expect in (("broken", False, "unknown signing key"), ("fixed", True, None)):
    c = client(refetch_keys=refetch)
    c.login()
    idp.rotate_key()
    step(label, c.login, expect)

title(6, "Grant type is not enabled for the application")
step("broken", client(settings={"grants": {"refresh_token"}}).login, "grant type authorization_code is not enabled")
step("fixed", client().login)

title(7, "Token exchange gets a JWT, but the provider wants an opaque token")
grants = {"authorization_code", "refresh_token", "token_exchange"}
for label, fmt, expect in (("broken", "jwt", "Missing session for token"), ("fixed", "opaque", None)):
    c = client(settings={"grants": grants, "access_token_format": fmt})
    c.login()
    step(label, c.exchange, expect)

title(8, "The new refresh token is not saved")
for label, save, expect in (("broken", False, "already used"), ("fixed", True, None)):
    c = client(save_rotated=save)
    c.login()
    c.refresh()
    print(f"   {label:<7} first refresh works")
    step(label, c.refresh, expect)

title("+", "Attacks the client must refuse")
c = client()
c.login()
head, body, sig = c.tokens["id_token"].split(".")


def encode(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
admin = encode({**claims, "sub": "admin"})
step("edited", lambda: c.validate(f"{head}.{admin}.{sig}"), "signature is wrong")
step("alg none", lambda: c.validate(f"{encode({'alg': 'none'})}.{admin}."), "is not allowed")

for server in (idp, app, other):
    server.close()
print("\nAll results as expected." if not failures else f"\n{failures} UNEXPECTED RESULT(S)")
sys.exit(1 if failures else 0)
