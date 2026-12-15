# Single sign-on: eight ways it breaks, and how to tell them apart

**Type:** identity / OpenID Connect troubleshooting. **Based on:** real support cases, anonymized and rebuilt from scratch.
**Run it:** needs Python 3.11+ and one library. No accounts and no internet after the install.

```bash
pip install -r requirements.txt
python lab.py
```

The lab starts a small identity provider on your own computer. It breaks the login in one way, shows the error, applies the fix and tries again.

![First part of the lab output](output.png)

## The case behind it: a login that worked, then timed out

A customer's desktop driver signed in through a cloud identity provider. The browser login succeeded, but the driver waited and then reported a **connection timeout**. The firewall had been checked and was fine.

**First idea, not enough:** the authorization code grant wasn't enabled (scenario 6). That was true, but fixing it didn't solve the problem.

So I set up my own tenant and reproduced it. There were two faults:

1. **The code went to the wrong application (scenario 2).** The setup guide used one application for both OpenID Connect and SAML. After login, the provider sent the browser to the SAML address instead of the driver's local address. The driver never got its code, so it timed out. It did work when the browser already had a session, which made it look random.
2. **The wrong kind of token (scenario 7).** The next step swapped the token for a SAML assertion. The provider answered `invalid_client: Missing session for token`. That sounds like a bad password, but it wanted an **opaque** token and had been given a JWT.

```
Broken:  driver -> browser login -> provider -> SAML address      driver waits, then times out
Fixed:   driver -> browser login -> provider -> driver's address -> token -> exchange for the SAML app
```

**Fix:** two applications, one for OpenID Connect and one for SAML, with the first allowed to request tokens for the second, and opaque access tokens.
**Until then:** a password-based sign-in kept the customer working.
**Result:** I tested the two-application setup and proposed it. The developers shipped it in a driver update with a corrected guide, and I verified that build.

## Symptom guide

| # | What you see | Likely cause | What to check |
|---|---|---|---|
| 1 | `redirect_uri is not registered` | The address differs slightly: slash, port, http/https | Compare both values character by character |
| 2 | Login looks fine, then a **timeout** | The code went to a different address | The browser's address bar or a network trace: where did the last redirect go? |
| 3 | `wrong audience` | The token is for another application | The `aud` value in the token |
| 4 | `token expired` right after login | The computer's clock is wrong | Compare the clock with `iat` and `exp` |
| 5 | Worked for months, then every login fails | The provider changed its signing key | Is the token's `kid` in the provider's current key list? |
| 6 | `unauthorized_client` | That grant type isn't enabled | The application's allowed grant types |
| 7 | `invalid_client` during a token exchange | Possibly the wrong token format, not the password | Does the token have three parts separated by dots? Then it's a JWT |
| 8 | Works, then fails at a **later** refresh | The new refresh token wasn't saved | Does the stored refresh token change after each refresh? |

Scenarios 2, 6 and 7 come straight from the case above. Scenario 8 is a fault I also met in another product's sign-in. The rest are common faults I added.

## Security checks

The client also refuses two attacks: a token whose user was changed to `admin`, and a token that says it needs no signature (`alg: none`). Don't "fix" a login by switching off checks for signature, issuer, audience or expiry.

## What I learned

1. "Timeout" doesn't always mean network. Ask which step never got its answer.
2. The first thing you find wrong may not be the cause. Fix it, then test again.
3. Error names can mislead. Compare a working request with a failing one.
4. Your own test tenant beats guessing from screenshots.

## Files

| File | What it does |
|---|---|
| `mock_idp.py` | The small identity provider. For this lab only |
| `oidc_client.py` | The client, with full token checks |
| `lab.py` | The scenarios |

## Limits and next steps

- The provider is a simplified copy. Real providers use different error texts.
- SAML is explained here but not run in the lab yet.
- Next: repeat the scenarios on a Microsoft Entra ID test tenant and add the real error codes.
