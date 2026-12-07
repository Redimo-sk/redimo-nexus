#!/bin/bash
# Disposable Ubuntu 24.04 systemd namespace. No external interface or inherited accounts.
set -euo pipefail
[[ $EUID = 0 && $# = 3 ]] || { echo "usage: root $0 B2.zip Z7.zip /path/to/systemd-nspawn" >&2; exit 64; }
if [[ ${Z7_NS:-} != 1 ]]; then
    exec unshare --mount --propagation private env Z7_NS=1 bash "$0" "$@"
fi
src=$(cd "$(dirname "$0")" && pwd -P)
tmp=$(mktemp -d /var/tmp/z7-systemd.XXXXXXXX)
root=$tmp/root
mkdir -p "$root"/{usr,etc/systemd/system,root,run,var/lib/dpkg,var/lib/redimo-nexus-setup,opt/redimo-nexus/releases,home/qa} "$tmp"/{upper,work}
cleanup() {
    if mountpoint -q "$root/usr"; then umount "$root/usr" || return; fi
    rm -rf -- "$tmp"
}
trap cleanup EXIT
# The Ubuntu system programs are a read-only lower layer. Mask /usr/local and site applications.
mount -t overlay overlay -o "lowerdir=/usr,upperdir=$tmp/upper,workdir=$tmp/work" "$root/usr"
for name in bin sbin lib lib64; do ln -s usr/"$name" "$root/$name"; done
for path in local lib/redimo-nexus; do
    mkdir -p "$root/usr/$path"
    mount -t tmpfs -o size=8m,mode=0755 tmpfs "$root/usr/$path"
done
trap 'umount "$root/usr/lib/redimo-nexus"; umount "$root/usr/local"; cleanup' EXIT
tr -d '-' </proc/sys/kernel/random/uuid > "$root/etc/machine-id"
ln -s /dev/null "$root/etc/systemd/system/systemd-firstboot.service"
install -m 0644 /usr/lib/os-release "$root/etc/os-release"
printf 'root:x:0:0:root:/root:/bin/bash\nqa:x:1010:1010:qa:/home/qa:/bin/bash\nnexus-console:x:1011:1012:nexus:/run:/usr/sbin/nologin\nnobody:x:65534:65534:nobody:/:/usr/sbin/nologin\n' > "$root/etc/passwd"
printf 'root:x:0:\nqa:x:1010:\nnexus-owners:x:1012:nexus-console\nnogroup:x:65534:\n' > "$root/etc/group"
printf 'passwd: files\ngroup: files\nshadow: files\nhosts: files\n' > "$root/etc/nsswitch.conf"
mkdir -p "$root/etc/pam.d" "$root/etc/security" "$root/var/log" "$root/tmp"
printf 'auth sufficient pam_rootok.so\naccount required pam_permit.so\nsession required pam_permit.so\n' > "$root/etc/pam.d/runuser"
chmod 1777 "$root/tmp"
chown 1010:1010 "$root/home/qa"
dpkg-query -s tmux > "$root/var/lib/dpkg/status"
install -m 0600 "$1" "$root/root/b2.zip"
install -m 0600 "$2" "$root/root/z7.zip"
install -m 0644 "$src/upgrade_owner_sso_offline.py" "$src/nexus_upgrade_fixture.py" "$root/root"
install -m 0644 "$src/nexus_upgrade_fixture.py" "$root/opt/health.py"
python3 - "$root" <<'PY'
from pathlib import Path
import hashlib,sys,zipfile
r=Path(sys.argv[1])
with zipfile.ZipFile(r/'root/b2.zip') as pkg:
    pin=hashlib.sha256(pkg.read("SHA256SUMS")).hexdigest()
    assert pin=="66a2305a57104668c7bdf45fe74769f98505c81e7e503f77fb4a45797c5da63b"
    slot=r/'opt/redimo-nexus/releases'/pin
    slot.mkdir()
    for name in pkg.namelist():
        assert Path(name).name==name
        (slot/name).write_bytes(pkg.read(name))
    (r/'opt/redimo-nexus/current').symlink_to('releases/'+pin)
    (r/'var/lib/redimo-nexus-setup/revision').write_text(pin+'\n')
    (r/'var/lib/redimo-nexus-setup/owner').write_text('qa\n')
    for name in ('redimo-nexus-cockpit.socket','redimo-nexus-cockpit.service','redimo-nexus-cockpit-prepare.service'):
        (r/'etc/systemd/system'/name).write_bytes(pkg.read(name))
    for name,dest in (
        ("redimo-nexus-pty.service","etc/systemd/system/redimo-nexus-pty@.service"),
        ("redimo-nexus-pty-control.service","etc/systemd/system/redimo-nexus-pty-control@.service"),
        ("redimo-nexus-pty-control.socket","etc/systemd/system/redimo-nexus-pty-control@.socket"),
        ("attach-personal-terminal.py","usr/lib/redimo-nexus/attach-personal-terminal.py"),
        ("redimo-nexus-cockpit-policy.py","usr/local/libexec/redimo-nexus-cockpit-policy.py"),
    ):
        f=r/dest
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(pkg.read(name))
PY
ln -s /dev/null "$root/etc/systemd/system/cockpit.socket"
cat > "$root/etc/systemd/system/redimo-nexus.service" <<'EOF'
[Unit]
Description=Isolated source and owner boundary test endpoint
[Service]
ExecStart=/usr/bin/python3 -IB /opt/health.py service /opt/redimo-nexus 18745 /tmp
EOF
cat > "$root/etc/systemd/system/z7-qa.service" <<'EOF'
[Unit]
Description=Isolated OS acceptance
After=basic.target
[Service]
Type=oneshot
ExecStart=/bin/bash /root/probe.sh
ExecStopPost=/usr/bin/systemctl --no-block poweroff
EOF
cat > "$root/root/probe.sh" <<'EOF'
set -eu
exec >/root/qa-log 2>&1
old=66a2305a57104668c7bdf45fe74769f98505c81e7e503f77fb4a45797c5da63b
new=d7f5df071ea7d35bc21a93d686b3bd0e69e9eb30261e2144d376c8c75b7eefc1
gate=(/usr/bin/python3 -IB /root/upgrade_owner_sso_offline.py)
start() { systemctl start redimo-nexus.service redimo-nexus-cockpit.socket; }
stop() { systemctl stop redimo-nexus-cockpit.socket redimo-nexus.service; }
start
systemctl start redimo-nexus-pty@1010.service redimo-nexus-pty-control@1010.socket
tm=(runuser -u qa -- /usr/bin/tmux -S /run/redimo-nexus-pty/1010/server)
"${tm[@]}" new-session -d -s qa-proof 'exec sleep 180'
pid=$("${tm[@]}" display-message -t qa-proof -p '#{pane_pid}')
survives() {
    test "$pid" = "$("${tm[@]}" display-message -t qa-proof -p '#{pane_pid}')"
    systemctl is-active --quiet redimo-nexus-pty-control@1010.socket
}
endpoint=/run/redimo-nexus-pty-control/1010.sock
test "$(stat -c '%u:%g:%a' "$endpoint")" = 1011:1012:660
for attr in wrong-group wrong-owner wrong-mode; do
    case $attr in
        wrong-group) chgrp root "$endpoint" ;;
        wrong-owner) chown root "$endpoint" ;;
        wrong-mode) chmod 0666 "$endpoint" ;;
    esac
    if "${gate[@]}" plan --archive /root/z7.zip --approve-manifest "$new"; then exit 3; fi
    chown 1011:1012 "$endpoint"; chmod 0660 "$endpoint"
done
"${gate[@]}" plan --archive /root/z7.zip --approve-manifest "$new"
if "${gate[@]}" apply --archive /root/z7.zip --approve-manifest "$new"; then exit 2; fi
stop
"${gate[@]}" apply --archive /root/z7.zip --approve-manifest "$new"
start
"${gate[@]}" verify --approve-manifest "$new"
survives
stop
"${gate[@]}" rollback --approve-manifest "$old"
start
"${gate[@]}" verify --approve-manifest "$old"
survives
printf 'PASS checklist-SSO roundtrip: original pane %s; PTY control active; original external helper, socket and ACL restored.\n' "$pid" > /root/result
EOF
machine=z7-qa-${tmp##*.}
timeout -k 10 150 "$3" --quiet --settings=no --register=no --resolv-conf=off --link-journal=no \
    --private-network --machine="$machine" --directory="$root" --boot systemd.unit=z7-qa.service || true
if [[ ! -s "$root/root/result" ]]; then
    if [[ -f "$root/root/qa-log" ]]; then tail -20 "$root/root/qa-log"; fi
    echo "Real systemd acceptance did not complete." >&2
    exit 1
fi
cat "$root/root/result"
