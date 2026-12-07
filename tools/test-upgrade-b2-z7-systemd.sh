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
install -m 0644 "$src/upgrade_b2_z7.py" "$src/nexus_upgrade_fixture.py" "$root/root"
install -m 0644 "$src/nexus_upgrade_fixture.py" "$root/opt/health.py"
python3 - "$root" <<'PY'
from pathlib import Path
import hashlib,runpy,sys,zipfile
r=Path(sys.argv[1])
operator=runpy.run_path(str(r/'root/upgrade_b2_z7.py'))
for name in ('B2','Z7'):
    expected=operator[name]
    with zipfile.ZipFile(r/'root'/(name.lower()+'.zip')) as archive:
        assert hashlib.sha256(archive.read('SHA256SUMS')).hexdigest()==expected
    (r/'root'/(name.lower()+'.pin')).write_text(expected+'\n')
with zipfile.ZipFile(r/'root/b2.zip') as pkg:
    pin=hashlib.sha256(pkg.read("SHA256SUMS")).hexdigest()
    assert pin==operator["B2"]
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
Requires=sockets.target
After=basic.target sockets.target redimo-nexus-pty@1010.service redimo-nexus-pty-control@1010.socket
[Service]
Type=oneshot
ExecStart=/bin/bash /root/probe.sh
ExecStopPost=/usr/bin/systemctl --no-block poweroff
EOF
cat > "$root/root/probe.sh" <<'EOF'
set -euo pipefail
export LC_ALL=C
exec >>/root/qa-log 2>&1
boot=$(cat /proc/sys/kernel/random/boot_id)
[[ $boot =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]]
b2=$(cat /root/b2.pin)
z7=$(cat /root/z7.pin)
sock=/run/redimo-nexus-pty/1010/server
user_tmux=(runuser -u qa -- /usr/bin/tmux -S "$sock")
if [[ -f /root/first-boot ]]; then
    [[ $boot != "$(cat /root/first-boot)" ]]
    [[ $(readlink -f /opt/redimo-nexus/current) = "/opt/redimo-nexus/releases/$z7" ]]
    for unit in redimo-nexus-pty@1010.service redimo-nexus-pty-control@1010.socket; do
        systemctl is-active --quiet "$unit"
    done
    test -S /run/redimo-nexus-pty-control/1010.sock
    systemd-analyze verify --man=no redimo-nexus-pty@1010.service redimo-nexus-pty-control@1010.socket redimo-nexus-pty-control@1010.service
    for attempt in {1..50}; do [[ -S $sock ]] && break; sleep 0.1; done
    "${user_tmux[@]}" new-session -d -s qa-reboot 'exec sleep 180'
    "${user_tmux[@]}" has-session -t '=qa-reboot'
    systemd-cat -t z7-proof echo "boot-$boot"
    journalctl --sync
    journalctl -b --no-pager -o cat > /root/boot-journal
    grep -Fxq "boot-$boot" /root/boot-journal
    if grep -Ei 'ordering cycle|job .*cancel(l)?ed|job .*deleted to break' /root/boot-journal; then exit 4; fi
    printf 'PASS two distinct guest boots %s %s, PTY and control active, tmux accessible, journal and units verified\n' "$(cat /root/first-boot)" "$boot" > /root/result
    exit 0
fi
gate=(/usr/bin/python3 -IB /root/upgrade_b2_z7.py)
systemctl start redimo-nexus.service redimo-nexus-cockpit.socket
# Enforce the package owner boundary and fail closed on a preexisting unit override.
if SUDO_USER=other "${gate[@]}" plan --archive /root/z7.zip --approve-manifest "$z7"; then exit 2; fi
mkdir /etc/systemd/system/redimo-nexus-pty@.service.d
if "${gate[@]}" plan --archive /root/z7.zip --approve-manifest "$z7"; then exit 3; fi
rmdir /etc/systemd/system/redimo-nexus-pty@.service.d
"${gate[@]}" plan --archive /root/z7.zip --approve-manifest "$z7"
"${gate[@]}" apply --archive /root/z7.zip --approve-manifest "$z7"
# Create a real synthetic session on the newly activated isolated per-owner service.
"${user_tmux[@]}" new-session -d -s qa-proof 'exec sleep 180'
before=$("${user_tmux[@]}" list-panes -t qa-proof -F '#{pane_pid}')
"${gate[@]}" rollback --approve-manifest "$b2"
after=$("${user_tmux[@]}" list-panes -t qa-proof -F '#{pane_pid}')
test "$before" = "$after"
test -S "$sock"
test ! -e /run/redimo-nexus-pty-control/1010.sock
test "$(readlink -f /opt/redimo-nexus/current)" = "/opt/redimo-nexus/releases/$b2"
systemctl is-active --quiet redimo-nexus-pty@1010.service
"${gate[@]}" apply --archive /root/z7.zip --approve-manifest "$z7"
again=$("${user_tmux[@]}" list-panes -t qa-proof -F '#{pane_pid}')
test "$before" = "$again"
test -S /run/redimo-nexus-pty-control/1010.sock
printf 'B2-Z7-B2-Z7 PASS same pane PID %s + verified control offline/online\n' "$after"
printf '%s\n' "$boot" > /root/first-boot
EOF
machine=z7-qa-${tmp##*.}
for phase in first-boot result; do
    if ! timeout -k 10 150 "$3" --quiet --settings=no --register=no --resolv-conf=off --link-journal=no \
        --private-network --machine="$machine" --directory="$root" --boot systemd.unit=z7-qa.service ||
        [[ ! -s "$root/root/$phase" ]]; then
        if [[ -f "$root/root/qa-log" ]]; then tail -20 "$root/root/qa-log"; fi
        echo "Real systemd acceptance failed at $phase." >&2
        exit 1
    fi
done
cat "$root/root/result"
