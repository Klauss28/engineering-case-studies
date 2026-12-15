# "The server has all the certificates", but Java still rejects it

**Type:** TLS / PKI troubleshooting. **Based on:** a real support case, anonymized and rebuilt from scratch.
**Run it:** needs OpenSSL, Bash and JDK 17+. No accounts and no internet.

```bash
bash build-chain.sh     # builds a throwaway CA and six server keystores in ./out
java ChainLab.java      # starts a TLS server with each one and connects with a Java client
```

## The problem

A company renewed the TLS certificate on an API server, and its Java clients stopped connecting:

```
SunCertPathBuilderException: unable to find valid certification path to requested target
```

It looked like a server bug or a failed upgrade. Two limits made it harder:

- The clients belonged to other companies, so adding a certificate to their trust stores wasn't an option.
- The customer had checked the certificate file and said it contained every certificate.

## What was going on

The public CA had moved to a **new root**. Older Java clients didn't trust it yet. CAs solve this with a **cross-signed certificate**: the new root, signed by the old one.

```
   Old Root (clients trust this)
      |
      |  signs
      v
   New Root, cross-signed     <- same name and key as the self-signed New Root
      |
      v
   Intermediate  ->  server certificate
```

So two different certificates have the same subject, `Lab Root - New`. Only the issuer tells them apart:

| Certificate | Subject | Issuer | Helps an old client? |
|---|---|---|---|
| Self-signed | Lab Root - New | Lab Root - **New** | No, the path ends at a root it doesn't trust |
| Cross-signed | Lab Root - New | Lab Root - **Old** | Yes, it leads back to the old root |

## Results

The same server certificate and key every time. Only the extra certificates in the keystore change.

| Keystore contents | Client trusts old root only | Client trusts both roots |
|---|---|---|
| 1. Leaf only | Rejected | Rejected |
| 2. Leaf + intermediate | Rejected | Accepted |
| **3. Leaf + intermediate + cross** | **Accepted** | **Accepted** |
| 4. Leaf + intermediate + self-signed new root | Rejected | Accepted |
| 5. Everything, self-signed listed first | **Rejected** | Accepted |
| 6. Everything, cross listed first | Accepted | Accepted |

### The surprise: rows 5 and 6

Both files hold the same four certificates. One works and one doesn't.

When Java loads a PKCS12 file it builds the server's chain by following names: who issued this certificate? Two certificates answer to `Lab Root - New`, and Java kept the one listed first. The other is silently dropped, so the file has 4 certificates and Java loads 3:

```bash
openssl pkcs12 -in out/5-everything-selfsigned-first.pfx -passin pass:changeit -nokeys | grep -c BEGIN
keytool -list -v -keystore out/5-everything-selfsigned-first.pfx -storepass changeit | grep "chain length"
```

So "the file has all the certificates" can be true, and the server can still send the wrong chain.

I saw this first-one-wins behaviour on OpenJDK 25 and 26. Don't rely on it: leave the self-signed root out.

## Root cause

- The clients trusted only the old root.
- The server didn't send the cross-signed certificate, so there was no path back to it.
- Java doesn't download missing certificates by default. Some other clients, including many browsers, can, so testing in a browser can hide this fault.

## The fix

Put exactly these in the server keystore: **private key, server certificate, intermediate, cross-signed certificate**. Leave every self-signed root out. No client has to change.

**Outcome:** I reproduced the customer's exact error in a lab and gave them this recipe for the Java version of the server they were moving to. They hadn't confirmed the final result when I wrote this.

## How to check a real server

```bash
openssl s_client -connect HOST:443 -servername HOST -showcerts </dev/null
```

Read the `s:` (subject) and `i:` (issuer) lines from top to bottom. The last issuer must be a root that your **oldest** client trusts.

## What I learned

1. Check what the server **sends**, not what the file contains.
2. Compare certificates by issuer and fingerprint, never by name.
3. "It works in my browser" proves nothing about a Java client.
4. A small lab settles an argument faster than another round of emails.

## Limits

- This lab shows how Java servers build a chain from a keystore. Windows servers build it from the Windows certificate stores, so the fix there is different.
- The keys and the password `changeit` are made for this lab. `out/` is in `.gitignore` and must never be used for anything real.
