#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# B1 2(d): root only inside the disposable container. The launcher code comes read-only from /src (commit in /src/COMMIT).
set -u
mkdir -p /opt/redimo-nexus/current && cp -a /src/. /opt/redimo-nexus/current/
echo "commit $(cat /src/COMMIT 2>/dev/null)"
add() { echo "$1:x:$2:$2::/nonexistent:/usr/sbin/nologin" >> /etc/passwd; echo "$1:x:$2:" >> /etc/group; }
add nexus-bridge-registrar 990; add nx-holder 4000; add nx-other 4001; add nxbridge-7 61007
mkdir -p /etc/redimo-nexus && printf '{"holders":["nx-holder"],"worker_uid_range":[61000,61999]}\n' > /etc/redimo-nexus/bridge-launcher.json && chmod 0644 /etc/redimo-nexus/bridge-launcher.json
install -d -o 990 -g 990 -m 0755 /run/redimo-nexus-bridge
python3 -I -B /opt/redimo-nexus/current/nexus_bridge_launcher.py 2>&1; rc=$?
[ $rc = 2 ] && echo "PASS launcher_refuses_root rc=$rc" || echo "FAIL launcher_refuses_root rc=$rc"
setpriv --reuid=990 --regid=990 --clear-groups --inh-caps=-all,+setuid,+setgid,+setpcap --ambient-caps=-all,+setuid,+setgid,+setpcap \
  --bounding-set=-all,+setuid,+setgid,+setpcap --no-new-privs env -i PATH=/usr/bin:/bin LANG=C.UTF-8 python3 -I -B /qa/neg.py &
P=$!
for i in $(seq 100); do [ -e /run/redimo-nexus-bridge/ready ] && break; sleep 0.2; done
CL='import socket;s=socket.socket(socket.AF_UNIX);s.connect("/run/redimo-nexus-bridge/launch.sock");print(s.recv(16).decode().strip())'
r=$(setpriv --reuid=4001 --regid=4001 --clear-groups python3 -I -c "$CL" 2>&1); [ "$r" = denied ] && echo "PASS peercred_foreign_nx_other_denied" || echo "FAIL peercred_foreign_nx_other_denied $r"
r=$(python3 -I -c "$CL" 2>&1); [ "$r" = denied ] && echo "PASS peercred_root_denied" || echo "FAIL peercred_root_denied $r"
touch /run/redimo-nexus-bridge/done
wait $P; echo "NEG_RC=$?"