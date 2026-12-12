#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin LANG=C.UTF-8 TZ=UTC
if [[ ${1:-} != isolated ]]; then
    [[ $(id -u) != 0 && $# -ge 1 && $# -le 2 ]] || { echo "Use a regular user and pass the Git tar archive, optionally the directory of verified Ubuntu packages."; exit 2; }
    script=$(realpath -e -- "$0")
    archive=$(realpath -e -- "$1")
    [[ -f $archive ]]
    packages=
    if [[ $# = 2 ]]; then packages=$(realpath -e -- "$2"); [[ -d $packages ]]; fi
    exec env -i PATH="$PATH" LANG="$LANG" TZ="$TZ" ORIGINAL_NS="$(readlink /proc/self/ns/net)" \
      unshare --user --map-root-user --mount --net --propagation private /bin/bash "$script" isolated "$archive" "$packages"
fi
[[ $(id -u) = 0 && $(readlink /proc/self/ns/net) != "${ORIGINAL_NS:?}" ]]
[[ $(awk 'NR==1 {print $3}' /proc/self/uid_map) = 1 ]]
[[ $(awk 'NR==1 {print $2}' /proc/self/uid_map) != 0 ]]
python3 -IB -c 'import socket;assert {name for _,name in socket.if_nameindex()}=={"lo"}'
cd -- "$(dirname -- "$0")"
sha256sum --quiet -c SHA256SUMS
w=$PWD
tmp=$(mktemp -d -- /tmp/nxqa.XXXXXXXX)
pid=
cleanup() {
  if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  cd /
  umount -i -l -- "$tmp"
  rmdir "$tmp"
}
trap cleanup EXIT
mount -t tmpfs -o size=512m,mode=700 nxtest "$tmp"
export HOME="$tmp" TMPDIR="$tmp"
mkdir "$tmp/product"
python3 -IB - "$2" "$tmp/product" <<'PY'
from pathlib import Path
import hashlib,sys,tarfile
out=Path(sys.argv[2])
with tarfile.open(sys.argv[1]) as archive:
    revision=archive.pax_headers.get('comment')
    index={'92fd8d29a29c7b6c5b261f84e2552f499f7bbfd0':'BASE.sha256',
           'e6fb02901beedfccc871e9077a04401fbe32327e':'BASE-0092.sha256'}[revision]
    expected={name:digest for digest,name in (r.split('  ',1) for r in Path(index).read_text().splitlines())}
    for member in archive:
        if member.name not in expected:
            continue
        assert member.isfile()
        data=archive.extractfile(member).read()
        assert hashlib.sha256(data).hexdigest()==expected.pop(member.name),member.name
        f=out/member.name
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(data)
        f.chmod(0o700 if member.mode&0o111 else 0o600)
assert not expected
print('BASE',revision[:8],'verified')
PY
if [[ -n $3 ]]; then
  mkdir "$tmp/software"
  (
    cd -- "$3"
    sha256sum --quiet -c "$w/UBUNTU.sha256"
    while read -r hash file; do
      [[ "$file" = *.deb && "$file" != */* ]]
      dpkg-deb -x "$file" "$tmp/software"
    done < "$w/UBUNTU.sha256"
  )
  B="$tmp/software/usr"
  export LD_LIBRARY_PATH="$B/lib/x86_64-linux-gnu" PYTHONPATH="$B/lib/python3/dist-packages"
else
  B=/usr
fi
export PATH="$B/bin:$B/sbin:/usr/bin:/bin"
cp ../../tools/pending-migrations/k9-api-slot.sql "$tmp/slot.sql"
cp test-slot.py "$tmp/test-slot.py"
cd "$tmp/product"
patch --batch --fuzz=0 -s -p1 < "$w/xai-2001357-instance.patch"
mount -t tmpfs -o size=32m,mode=755 nxrun /run
mount -t tmpfs -o size=128m,mode=755 nxlib /var/lib
q="$tmp/maria"
mkdir "$q"
touch "$q/.xai-lifecycle-disposable"
"$B/bin/mariadb-install-db" --no-defaults --basedir="$B" --datadir="$q/db" --user=root \
  --auth-root-authentication-method=normal >"$q/init" 2>&1 || { echo "Private instance setup failed."; exit 1; }
"$B/sbin/mariadbd" --no-defaults --basedir="$B" --datadir="$q/db" --user=root --socket="$q/s" \
  --pid-file="$q/pid" --skip-networking --log-error="$q/error" &
pid=$!
db() { "$B/bin/mariadb" --no-defaults -uroot --socket="$q/s" -NB "$@"; }
for i in {1..80}; do if db -e 'SELECT 1' >/dev/null 2>&1; then break; fi; sleep .2; done
db -e 'SELECT VERSION(),@@skip_networking'
python3 -IB foundation/nexus_migrate.py apply --clean --socket "$q/s" --client "$B/bin/mariadb" >"$q/migrate" 2>&1 || { echo "Schema migration failed."; exit 1; }
echo MIGRATED
if [[ -f foundation/k9-model-change.sql ]]; then
  old_scope=$(db nexus -e "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='k9_work_scope'")
  [[ $old_scope == *,agent_id ]]
fi
db nexus < "$tmp/slot.sql"
db nexus < "$tmp/slot.sql"
echo INSTALLED-TWICE
if [[ -n ${old_scope:-} ]]; then
  new_scope=$(db nexus -e "SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='k9_work_scope'")
  [[ $new_scope = "$old_scope" ]]
  echo PRESERVED-0092-COLUMNS
fi
sed -n '/^SET @terms=/,/^CALL readiness_bind_selected_managers();/p' tools/test-xai-account-lifecycle.sh | db nexus >/dev/null
python3 -Bu "$tmp/test-slot.py" "$q/s"
