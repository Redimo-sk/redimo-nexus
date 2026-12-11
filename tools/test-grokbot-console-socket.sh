#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# foundation/grokbot-console-socket.py (ExecStartPost of the bots gateway), as root in a disposable container only:
# it creates the accounts nexus-console and nexus-grok-nexus and writes /run/redimo-nexus-brana-boti.
#   s1 the gateway opens vlastnik.sock after 15 s (later than the old 10 s): the ACL is set, exit 0, the wait is reported
#   s2 nexus mode with the account nexus-grok-nexus: b1.sock after 15 s gets its ACL as well
#   s3 the gateway process ends while the step waits: exit 3 within a few seconds, no ACL
#   s4 b1.sock never opens although the gateway is configured for it: exit 4 after the limit, never silently 0
#   s5 NEXUS_BRANA_B1_SPUSTAC_UID=off: only vlastnik.sock is required
set -u
[[ $EUID = 0 ]] || { echo "root in a disposable container only" >&2; exit 2; }
here=$(cd "$(dirname "$0")/.." && pwd)
step=$here/foundation/grokbot-console-socket.py
base=/run/redimo-nexus-brana-boti
fails=0
ok() { if [[ $2 = 1 ]]; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails+1)); fi; }
command -v setfacl >/dev/null || { echo "setfacl missing" >&2; exit 2; }
getent passwd nexus-console >/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin nexus-console
getent passwd nexus-grok-nexus >/dev/null || useradd --system --no-create-home --shell /usr/sbin/nologin nexus-grok-nexus

# A fake gateway: after $1 s it listens on the given sockets; $2 = "exit" ends it after 3 s without any socket.
gateway() {
    python3 -I -c '
import socket, sys, time
delay, mode = float(sys.argv[1]), sys.argv[2]
if mode == "exit":
    time.sleep(3); sys.exit(1)
time.sleep(delay)
held = []
for path in sys.argv[3:]:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); s.bind(path); s.listen(4); held.append(s)
time.sleep(600)
' "$@" >/dev/null 2>&1 &
    echo $!
}
fresh() { rm -rf "$base"; mkdir -p "$base"; chmod 0750 "$base"; }
acl() { getfacl -p "$1" 2>/dev/null | grep -c "^user:$2:$3$"; }

fresh; pid=$(gateway 15 run "$base/vlastnik.sock")
t0=$(date +%s); out=$(env -i PATH=/usr/bin:/bin MAINPID=$pid python3 -IB "$step" 2>&1); rc=$?; t1=$(date +%s)
kill $pid 2>/dev/null; wait $pid 2>/dev/null
ok "s1 vlastnik.sock po 15 s: rc $rc za $((t1-t0)) s, ACL konzoly, hlaska: $out" \
   $([[ $rc = 0 && $(acl "$base/vlastnik.sock" nexus-console rw-) = 1 && $(acl "$base" nexus-console --x) = 1 && $out == *"after 1"*"limit 60 s"* ]] && echo 1 || echo 0)

fresh; pid=$(gateway 15 run "$base/vlastnik.sock" "$base/b1.sock")
out=$(env -i PATH=/usr/bin:/bin MAINPID=$pid NEXUS_MOST_ULOZISKO=nexus python3 -IB "$step" 2>&1); rc=$?
kill $pid 2>/dev/null; wait $pid 2>/dev/null
ok "s2 b1.sock po 15 s v rezime nexus: rc $rc, ACL spustaca B1: $out" \
   $([[ $rc = 0 && $(acl "$base/b1.sock" nexus-grok-nexus rw-) = 1 && $(acl "$base" nexus-grok-nexus --x) = 1 && $out == *"b1.sock"* ]] && echo 1 || echo 0)

fresh; pid=$(gateway 0 exit)
t0=$(date +%s); out=$(env -i PATH=/usr/bin:/bin MAINPID=$pid python3 -IB "$step" 2>&1); rc=$?; t1=$(date +%s)
wait $pid 2>/dev/null
ok "s3 zanik brany pocas cakania: rc $rc za $((t1-t0)) s, bez ACL: $out" \
   $([[ $rc = 3 && $((t1-t0)) -le 10 && $(acl "$base" nexus-console --x) = 0 ]] && echo 1 || echo 0)

fresh; pid=$(gateway 1 run "$base/vlastnik.sock")
t0=$(date +%s); out=$(env -i PATH=/usr/bin:/bin MAINPID=$pid NEXUS_MOST_ULOZISKO=nexus python3 -IB "$step" 2>&1); rc=$?; t1=$(date +%s)
kill $pid 2>/dev/null; wait $pid 2>/dev/null
ok "s4 b1.sock sa neotvori: rc $rc po $((t1-t0)) s, nie ticho: $out" \
   $([[ $rc = 4 && $((t1-t0)) -ge 59 && $out == *"b1.sock did not start within 60 s"* ]] && echo 1 || echo 0)

fresh; pid=$(gateway 2 run "$base/vlastnik.sock")
out=$(env -i PATH=/usr/bin:/bin MAINPID=$pid NEXUS_MOST_ULOZISKO=nexus NEXUS_BRANA_B1_SPUSTAC_UID=off python3 -IB "$step" 2>&1); rc=$?
kill $pid 2>/dev/null; wait $pid 2>/dev/null
ok "s5 B1 vypnute (off): len vlastnik.sock, rc $rc: $out" \
   $([[ $rc = 0 && $out != *"b1.sock"* ]] && echo 1 || echo 0)

rm -rf "$base"
echo "console_socket_fails=$fails"
[[ $fails = 0 ]]
