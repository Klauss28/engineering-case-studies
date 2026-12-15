#!/usr/bin/env bash
# Builds a throwaway PKI that copies the shape of a public CA moving to a new root.
#
#   Old Root (trusted by clients)          New Root (self-signed, NOT trusted yet)
#        |                                      |
#        | signs                                | same name and key as the cross cert
#        v                                      v
#   New Root, cross-signed by Old Root  ==  New Root
#        |
#        v
#   Intermediate -> leaf (localhost)
#
# Output goes to ./out. All keys are lab keys: never use them anywhere else.
set -euo pipefail
export MSYS_NO_PATHCONV=1          # stop Git Bash rewriting /CN=... as a path
cd "$(dirname "$0")"
rm -rf out && mkdir -p out && cd out

PASS=changeit                      # lab-only keystore password
DAYS=825

key()  { openssl ecparam -name prime256v1 -genkey -noout -out "$1.key"; }
csr()  { openssl req -new -key "$1.key" -subj "$2" -out "$1.csr"; }

cat > ca.ext <<'EOF'
basicConstraints=critical,CA:TRUE
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
EOF
cat > leaf.ext <<'EOF'
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost
EOF

# 1. The old root, which every client already trusts
key old-root
openssl req -x509 -new -key old-root.key -subj "/O=Lab CA/CN=Lab Root - Old" -days $DAYS \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -out old-root.crt

# 2. The new root: one key and one name, but two certificates
key new-root
openssl req -x509 -new -key new-root.key -subj "/O=Lab CA/CN=Lab Root - New" -days $DAYS \
  -addext "keyUsage=critical,keyCertSign,cRLSign" -out new-root-selfsigned.crt
csr new-root "/O=Lab CA/CN=Lab Root - New"
openssl x509 -req -in new-root.csr -CA old-root.crt -CAkey old-root.key -CAcreateserial \
  -days $DAYS -extfile ca.ext -out new-root-cross.crt 2>/dev/null

# 3. Intermediate and server certificate
key intermediate; csr intermediate "/O=Lab CA/CN=Lab Intermediate"
openssl x509 -req -in intermediate.csr -CA new-root-selfsigned.crt -CAkey new-root.key \
  -CAcreateserial -days $DAYS -extfile ca.ext -out intermediate.crt 2>/dev/null
key leaf; csr leaf "/CN=localhost"
openssl x509 -req -in leaf.csr -CA intermediate.crt -CAkey intermediate.key \
  -CAcreateserial -days 365 -extfile leaf.ext -out leaf.crt 2>/dev/null

# 4. Six server keystores that differ only in which certificates they carry
pfx() { # name, extra certificates...
  local name=$1; shift
  if [ $# -gt 0 ]; then cat "$@" > "$name.chain.pem"; extra=(-certfile "$name.chain.pem"); else extra=(); fi
  openssl pkcs12 -export -inkey leaf.key -in leaf.crt "${extra[@]}" -name server \
    -passout "pass:$PASS" -out "$name.pfx"
}
pfx 1-leaf-only
pfx 2-leaf-intermediate              intermediate.crt
pfx 3-leaf-intermediate-cross        intermediate.crt new-root-cross.crt
pfx 4-leaf-intermediate-selfsigned   intermediate.crt new-root-selfsigned.crt
pfx 5-everything-selfsigned-first    intermediate.crt new-root-selfsigned.crt new-root-cross.crt
pfx 6-everything-cross-first         intermediate.crt new-root-cross.crt new-root-selfsigned.crt

rm -f ./*.csr ./*.ext ./*.srl ./*.chain.pem

echo "Same name, same key, different issuer:"
for c in new-root-selfsigned new-root-cross; do
  echo "  $c"
  openssl x509 -in $c.crt -noout -subject -issuer | sed 's/^/    /'
done
echo
echo "openssl verify, trusting only the old root:"
printf '  leaf + intermediate         : '
{ openssl verify -CAfile old-root.crt -untrusted intermediate.crt leaf.crt 2>&1 || true; } | grep -E 'error [0-9]+'
cat intermediate.crt new-root-cross.crt > chain.tmp
printf '  leaf + intermediate + cross : '
openssl verify -CAfile old-root.crt -untrusted chain.tmp leaf.crt 2>&1 | tail -1
rm chain.tmp
