#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Test of nexus_pki.py with a stand-in vault (a file in the test folder). No real vault, no real key is touched.
# Usage: test_nexus_pki.sh [folder with PyMySQL for importing nexus_core]
# Checks: CA and server certificate are valid and chain, the key goes only to the vault writer and its answer is checked,
# refusals (existing CA, wrong or missing CA key, failed or lying vault writer, mismatching key), nexus_core accepts the
# key format and a TLS handshake against only this CA works and against another CA fails (both only when the M1
# core is in the tree), no output ever shows a key.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
PKI="$HERE/nexus_pki.py"
CORE="$HERE/../../core/nexus_core.py"
PYM="${1:-}"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
ok=0; fail=0
pass() { ok=$((ok+1)); echo "OK   $*"; }
bad() { fail=1; echo "FAIL $*"; }
check() { [ "$2" = "$3" ] && pass "$1 ($2)" || bad "$1: got [$2] expected [$3]"; }
echo "utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) pki_sha256=$(sha256sum "$PKI" | cut -c1-16)"
python3 -c "import cryptography, sys; print('python', sys.version.split()[0], 'cryptography', cryptography.__version__)"

# stand-in vault writer: same interface and answer as the real vault writer; MODE=fail|lie for the refusal cases
cat > "$WORK/fake_put.py" <<'EOF'
import hashlib, json, os, sys
key, desc = sys.argv[1], sys.argv[2]
val = sys.stdin.buffer.read()
mode = os.environ.get("FAKE_PUT_MODE", "")
if mode == "fail":
    sys.stderr.write("ERROR 1064 near 'secret value would be here'\n"); sys.exit(1)
path = os.path.join(os.environ["FAKE_VAULT"], key)
with open(path, "wb") as f:
    f.write(val)
with open(os.path.join(os.environ["FAKE_VAULT"], key + ".desc"), "w") as f:
    f.write(desc)
sha = hashlib.sha256(val).hexdigest()[:8]
if mode == "lie":
    sha = "00000000"
print("ok id=%d kluc=%s dlzka=%d sha8=%s" % (len(os.listdir(os.environ["FAKE_VAULT"])), key, len(val), sha))
EOF
mkdir -p "$WORK/vault" "$WORK/certs"
export FAKE_VAULT="$WORK/vault"
PUT="python3 $WORK/fake_put.py"
run() { python3 -I "$PKI" --vault-put "$PUT" "$@" >> "$WORK/all.out" 2>> "$WORK/all.err"; }
runo() { python3 -I "$PKI" --vault-put "$PUT" "$@" 2>> "$WORK/all.err" > "$WORK/last.out"; local rc=$?; tee -a "$WORK/all.out" < "$WORK/last.out"; return $rc; }

# ---------- CA ----------
runo init-ca --cert "$WORK/certs/ca.crt" --vault-key nexus_test_ca_key > "$WORK/ca.json"; check "CA made" "$?" "0"
check "CA key went only to the vault, one line base64:PEM" "$(head -c 7 "$WORK/vault/nexus_test_ca_key")|$(wc -l < "$WORK/vault/nexus_test_ca_key")" "base64:|0"
check "CA certificate: CA, path length 0" "$(openssl x509 -in "$WORK/certs/ca.crt" -noout -text | grep -c 'CA:TRUE, pathlen:0')" "1"
check "answer names vault id and sha8, no key" "$(python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d['vault_key'], d['sha8']==__import__('hashlib').sha256(open(sys.argv[2],'rb').read()).hexdigest()[:8], d['ca'])" "$WORK/ca.json" "$WORK/vault/nexus_test_ca_key")" "nexus_test_ca_key True True"
run init-ca --cert "$WORK/certs/ca.crt" --vault-key nexus_test_ca_key; check "second CA over an existing certificate refused" "$?" "3"

# ---------- server certificate ----------
CAK=$(cat "$WORK/vault/nexus_test_ca_key")
NEXUS_CA_KEY="$CAK" runo issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/core.crt" --vault-key nexus_test_core_key \
  --cn nexus-core --ip 127.0.0.1 --dns nexus-core.test --days 30 > "$WORK/core.json"; check "server certificate made" "$?" "0"
check "chain verifies against the CA" "$(openssl verify -CAfile "$WORK/certs/ca.crt" "$WORK/certs/core.crt" 2>&1)" "$WORK/certs/core.crt: OK"
txt=$(openssl x509 -in "$WORK/certs/core.crt" -noout -text)
check "names, server use, not a CA" "$(echo "$txt" | grep -c 'IP Address:127.0.0.1, DNS:nexus-core.test')|$(echo "$txt" | grep -c 'TLS Web Server Authentication')|$(echo "$txt" | grep -c 'CA:FALSE')" "1|1|1"
check "validity as asked" "$(python3 -c "import json,sys,datetime as d; j=json.load(open(sys.argv[1])); a=d.datetime.fromisoformat(j['not_after'])-d.datetime.fromisoformat(j['not_before']); print(a.days)" "$WORK/core.json")" "30"
OTHER=$(python3 -c "import base64; from cryptography.hazmat.primitives.asymmetric import ec; from cryptography.hazmat.primitives import serialization as s
print('base64:' + base64.b64encode(ec.generate_private_key(ec.SECP384R1()).private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption())).decode())")
NEXUS_CA_KEY="$OTHER" run issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/x.crt" --vault-key nexus_test_x --cn x --ip 127.0.0.1
check "another CA key refused, nothing stored" "$?|$(ls "$WORK/vault" | grep -c nexus_test_x)|$(ls "$WORK/certs" | grep -c x.crt)" "5|0|0"
run issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/x.crt" --vault-key nexus_test_x --cn x --ip 127.0.0.1
check "missing CA key refused" "$?" "5"
NEXUS_CA_KEY="$CAK" run issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/x.crt" --vault-key nexus_test_x --cn x
check "server certificate without names refused" "$?" "2"
FAKE_PUT_MODE=fail NEXUS_CA_KEY="$CAK" run issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/x.crt" --vault-key nexus_test_x --cn x --ip 127.0.0.1
check "failed vault write: refused, no certificate" "$?|$(ls "$WORK/certs" | grep -c x.crt)" "4|0"
FAKE_PUT_MODE=lie NEXUS_CA_KEY="$CAK" run issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/x.crt" --vault-key nexus_test_x --cn x --ip 127.0.0.1
check "vault answer with another hash: refused, no certificate" "$?|$(ls "$WORK/certs" | grep -c x.crt)" "4|0"
check "vault writer error text never shown" "$(grep -c 'secret value would be here' "$WORK/all.err")" "0"
NEXUS_CA_KEY="$CAK" run issue-server --ca-cert "$WORK/certs/ca.crt" --cert "$WORK/certs/x.crt" --vault-key "Bad Key" --cn x --ip 127.0.0.1
check "vault key with spaces refused" "$?" "2"

# ---------- key check ----------
K=$(cat "$WORK/vault/nexus_test_core_key")
NEXUS_TEST_KEY="$K" run check-key --cert "$WORK/certs/core.crt" --env NEXUS_TEST_KEY; check "key from the vault matches the certificate" "$?" "0"
NEXUS_TEST_KEY="$OTHER" run check-key --cert "$WORK/certs/core.crt" --env NEXUS_TEST_KEY; check "other key does not match" "$?" "5"
NEXUS_TEST_KEY="base64:%%%" run check-key --cert "$WORK/certs/core.crt" --env NEXUS_TEST_KEY; check "garbage is refused" "$?" "5"

# ---------- nexus_core takes the key as the vault holds it; TLS against this CA only ----------
if [ -f "$CORE" ]; then
if [ -n "$PYM" ]; then export PYTHONPATH="$PYM"; fi
NEXUS_TLS_KEY="$K" python3 - "$CORE" "$WORK" > "$WORK/tls.out" 2>&1 <<'EOF'
import os, socket, ssl, sys, threading
sys.path.insert(0, os.path.dirname(sys.argv[1]))
import nexus_core
w = sys.argv[2]
ctxs = nexus_core.tls_contexts({"listen": [{"host": "127.0.0.1", "port": 1, "tls": {"cert": w + "/certs/core.crt", "key_env": "NEXUS_TLS_KEY"}}]})
print("env_cleared", "NEXUS_TLS_KEY" not in os.environ)
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(4)
port = srv.getsockname()[1]
def serve():
    for _ in range(2):
        c, _a = srv.accept()
        try:
            s = ctxs[0].wrap_socket(c, server_side=True)
            s.sendall(b"hello"); s.close()
        except (ssl.SSLError, OSError):
            c.close()
threading.Thread(target=serve, daemon=True).start()
cli = ssl.create_default_context(cafile=w + "/certs/ca.crt")
with socket.create_connection(("127.0.0.1", port), 5) as raw, cli.wrap_socket(raw, server_hostname="127.0.0.1") as s:
    print("handshake_ca", s.recv(5).decode(), s.version())
other = ssl.create_default_context()
try:
    with socket.create_connection(("127.0.0.1", port), 5) as raw, other.wrap_socket(raw, server_hostname="127.0.0.1") as s:
        print("handshake_system", "accepted")
except ssl.SSLCertVerificationError:
    print("handshake_system", "refused")
EOF
check "nexus_core loads the vault format and clears the variable" "$(grep -c 'env_cleared True' "$WORK/tls.out")" "1"
check "handshake with only this CA trusted" "$(grep -c 'handshake_ca hello TLSv1.3' "$WORK/tls.out")" "1"
check "system trust store does not accept the certificate" "$(grep -c 'handshake_system refused' "$WORK/tls.out")" "1"
else
  : > "$WORK/tls.out"
  echo "SKIP nexus_core TLS checks: the M1 core is not part of this tree"
fi

# ---------- nothing ever shows a key ----------
check "no key in any output" "$(cat "$WORK/all.out" "$WORK/all.err" "$WORK/tls.out" | grep -c -e 'PRIVATE KEY' -e 'LS0tLS1')" "0"
check "descriptions in the vault carry no key" "$(cat "$WORK"/vault/*.desc | grep -c -e 'PRIVATE KEY' -e 'LS0tLS1')" "0"
unset CAK K OTHER
echo "checks: $ok ok"
[ $fail -eq 0 ] && echo "RESULT PASS" || { echo "RESULT FAIL"; exit 1; }
