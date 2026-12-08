#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
  [[ $EUID = 0 && $# = 5 ]] || { echo 'Usage in disposable Linux QA only: runner SOURCE_ROOT VERIFIED_ARTIFACTS REVIEW_ASSERTIONS PRIVATE_PKG_USR|- simulated|official|schema|setup' >&2; exit 2; }
  [[ $5 = simulated || $5 = official || $5 = schema || $5 = setup ]] || exit 2
  exec /usr/bin/unshare --mount --propagation private --net --pid --fork --mount-proc -- /bin/bash "$(realpath "$0")" --inside "$(realpath "$1")" "$(realpath "$2")" "$(realpath "$3")" "$4" "$5"
fi
shift; w=$1; artifacts=$2; review=$3; extra=$4; mode=$5
[[ $$ = 1 && $EUID = 0 ]]
[[ "$(sha256sum < "$review" | cut -d' ' -f1)" = 351b0312bd3dc16f98d1633d196358541293249968b7a3715214976915899368 ]]
[[ "$(sha256sum < "$artifacts/bao" | cut -d' ' -f1)" = 3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8 ]]
[[ "$(sha256sum < "$artifacts/agy" | cut -d' ' -f1)" = e3750a6a1ff2fe9270e1ba85fecb3299e425aea6c372b8cc3ae4781803c83d82 ]]
mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /run
if [[ $extra != - ]]; then
    [[ -d $extra/bin && -d $extra/lib ]]
    mkdir -p /run/agy-pkgs
    mount -t overlay -o "ro,lowerdir=$(realpath "$extra"):/usr" overlay /run/agy-pkgs
    mount --bind /run/agy-pkgs /usr
fi
mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs /opt
mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp
mount -t devpts -o newinstance,mode=620,ptmxmode=666,gid=5 devpts /dev/pts
mount --bind /dev/pts/ptmx /dev/ptmx
ip link set lo up
r=/run/agy-accept
mkdir -p $r /opt/redimo-nexus/current; touch $r/isolated
printf 'root:x:0:0:root:/root:/bin/bash\nnobody:x:65534:65534:nobody:/:/usr/sbin/nologin\nnexus-console:x:542:542:QA console:/nonexistent:/usr/sbin/nologin\nnexus-agy:x:543:543:QA broker:/nonexistent:/usr/sbin/nologin\nqa-agy-owner:x:14219:14219:QA owner:/run/agy-accept/home:/bin/bash\n' > $r/passwd
printf 'root:x:0:\ntty:x:5:\nnogroup:x:65534:\nnexus-console:x:542:\nnexus-agy:x:543:\nqa-agy-owner:x:14219:\n' > $r/group
mount --bind $r/passwd /etc/passwd; mount --bind $r/group /etc/group
if [[ $mode = setup ]]; then
    # Provision just the local host in a disposable system directory. The shared provider
    # worker owns the vendor binary. There is no network or vendor client in /opt.
    [[ $(id -u nexus-agy) = 543 && $(id -g nexus-agy) = 543 ]]
    mount -t tmpfs -o mode=0755,nodev,nosuid tmpfs /etc/systemd/system
    install -m 0644 "$w/foundation/redimo-nexus-vault.service" /etc/systemd/system/
    mkdir -m 0700 "$r/bin"
    cat > "$r/bin/systemctl" <<'STUB'
#!/bin/sh
case "$*" in
    daemon-reload|'enable redimo-nexus-agy.service'|'enable --now redimo-nexus-agy.socket') printf '%s\n' "$*" >> /run/agy-accept/systemctl.calls ;;
    *) exit 30 ;;
esac
STUB
    chmod 0700 "$r/bin/systemctl"
    for cmd in groupadd useradd; do ln -s /bin/false "$r/bin/$cmd"; done
    export PATH="$r/bin:/usr/sbin:/usr/bin"
    for iteration in 1 2; do
        bash "$w/foundation/install-antigravity.sh" --configure-host
        for suffix in service socket; do
            n=redimo-nexus-agy.$suffix
            [[ $(stat -c '%u:%g:%a:%h' "/etc/systemd/system/$n") = 0:0:644:1 ]]
            cmp -s "$w/foundation/$n" "/etc/systemd/system/$n"
        done
        [[ ! -e /opt/redimo-nexus/providers/antigravity-1.5.26/agy ]]
    done
    [[ $(wc -l < "$r/systemctl.calls") = 6 ]]
    printf '%s\n' 'PASS host-only setup and repeat; official binary left to the common worker; both unit bytes, modes and activation requests checked. No systemd start.'
    exit 0
fi
for f in antigravity_control.py antigravity_enrollment.py antigravity_sandbox.py antigravity_profile_worker.py antigravity_vault_admin.py antigravity_personal.py antigravity_native.py antigravity-package.json antigravity-private-bus.conf attach-personal-terminal.py local_vault.py terminal_workspace.py; do install -m 0444 "$w/foundation/$f" "/opt/redimo-nexus/current/$f"; done
install -m 0555 "$artifacts/bao" "$r/bao"
if [ "$mode" = official ]; then install -d -m 0755 /opt/redimo-nexus/providers/antigravity-1.5.26; install -m 0555 "$artifacts/agy" /opt/redimo-nexus/providers/antigravity-1.5.26/agy; else install -m 0555 "$w/tools/antigravity-qa-provider.py" "$r/agy"; fi
install -m 0444 "$review" "$r/host_assertions.py"
install -m 0444 "$w/tools/antigravity_host_acceptance.py" "$r/qa.py"
# A new InnoDB instance for every run. No host database, default mysql configuration or existing socket is used.
mkdir -m 0700 "$r/db"
mariadb-install-db --no-defaults --basedir=/usr --datadir="$r/db" --auth-root-authentication-method=normal --skip-test-db >"$r/db-bootstrap.log" 2>&1
/usr/sbin/mariadbd --no-defaults --user=root --basedir=/usr --datadir="$r/db" --socket="$r/maria.sock" --pid-file="$r/db.pid" --skip-networking --log-error="$r/db.log" &
for unused in $(seq 1 100); do [[ -S "$r/maria.sock" ]] && break; sleep .1; done
db=(mariadb --no-defaults --protocol=socket --socket="$r/maria.sock" -uroot)
if [[ $mode = schema ]]; then
    # Copy the committed units into this run only. Require the exact registered personal unit.
    mkdir -m 0700 "$r/schema" "$r/fence"
    python3 -IB - "$w/foundation" "$r/schema" <<'PYQA'
import hashlib,json,sys
from pathlib import Path
src,dst=map(Path,sys.argv[1:])
expected={u["file"]:u["sha256"] for u in json.loads((src/"schema-migrations.json").read_bytes())["units"]}
for p in src.iterdir():
    if p.suffix in (".sql",".py") or p.name=="schema-migrations.json":
        raw=p.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=expected.get(p.name):raw=raw.replace(b"\r\n",b"\n")
        (dst/p.name).write_bytes(raw)
f=dst/"schema-migrations.json";m=json.loads(f.read_bytes());n="antigravity-personal-enrollment.sql"
rows=[u for u in m["units"] if u["file"]==n or u["id"]=="0079"]
if len(rows)!=1 or rows[0]["file"]!=n or rows[0]["id"]!="0079" or rows[0]["sha256"]!=hashlib.sha256((dst/n).read_bytes()).hexdigest():
    raise SystemExit("missing or mismatched 0079")
PYQA
    export NEXUS_FENCE_DIR="$r/fence"
    python3 -B "$r/schema/nexus_migrate.py" check
    python3 -B "$r/schema/nexus_migrate.py" apply --clean --socket "$r/maria.sock" >"$r/schema-run.log" || { tail -5 "$r/schema-run.log"; exit 1; }
    printf '%s\n' 'Clean schema and personal provider migration applied in the private database.'
    [[ $("${db[@]}" -BNe "SELECT COUNT(*) FROM nexus.schema_migration WHERE unit_id='0079' AND file_name='antigravity-personal-enrollment.sql' AND state='applied'") = 1 ]]
    [[ $("${db[@]}" -BNe "SELECT COUNT(*) FROM nexus.data_class WHERE table_name IN ('antigravity_personal_enrollment','antigravity_personal_history') AND column_name='' AND class='T3' AND unit_id='0079'") = 2 ]]
    "${db[@]}" -BNe "SELECT file_name,state,unit_id FROM nexus.schema_migration WHERE unit_id='0079'; SELECT table_name,class,unit_id FROM nexus.data_class WHERE table_name LIKE 'antigravity_personal_%' AND column_name='' ORDER BY table_name"
    exit 0
fi
"${db[@]}" -e "CREATE DATABASE nexus; CREATE ROLE nexus_owner_console; CREATE TABLE nexus.person(id BIGINT UNSIGNED PRIMARY KEY,person_key VARCHAR(64) UNIQUE,is_active TINYINT); INSERT INTO nexus.person VALUES(1,'foundation-owner',1); CREATE TABLE nexus.schema_migration(unit_id CHAR(4) PRIMARY KEY,file_name VARCHAR(120),state VARCHAR(12)); INSERT INTO nexus.schema_migration VALUES('0079','antigravity-personal-enrollment.sql','running'); CREATE TABLE nexus.data_class(table_name VARCHAR(80),column_name VARCHAR(80),class VARCHAR(8),retention_profile VARCHAR(40),purpose VARCHAR(128),unit_id CHAR(4), PRIMARY KEY(table_name,column_name));"
"${db[@]}" < "$w/foundation/antigravity-personal-enrollment.sql"
cd "$r"; exec /usr/bin/python3 -IB "$r/qa.py" "$r/host_assertions.py" "$mode"
