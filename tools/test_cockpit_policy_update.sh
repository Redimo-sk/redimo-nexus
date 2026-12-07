#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Supply the original verified B2 release directory (contains redimo-nexus-cockpit-policy.py).
set -euo pipefail
if [[ ${1:-} != --inside ]]; then
    [[ $EUID = 0 && $# = 1 ]]
    exec unshare --mount --net --pid --fork --mount-proc -- bash "$0" --inside "$(realpath -- "$1")"
fi
[[ $EUID = 0 && $# = 2 ]]
old=$2
src=$(cd -- "$(dirname -- "$0")/../foundation" && pwd -P)
tool=$src/install-cockpit-terminal.sh
name=redimo-nexus-cockpit-policy.py
mount --make-rprivate /
for dir in /usr/local /var/lib /etc/systemd/system /etc/pam.d; do
    mount -t tmpfs -o mode=0755 tmpfs "$dir"
done
test_dir=$(mktemp -d)
trap 'rm -rf -- "$test_dir"' EXIT
mkdir -p /usr/local/libexec /var/lib/redimo-nexus-setup
printf '%s\n' sample-owner >/var/lib/redimo-nexus-setup/owner
getent passwd >/dev/null
if ! getent passwd nexus-console >/dev/null; then
    cat /etc/passwd > "$test_dir/passwd"
    printf '%s\n' 'nexus-console:x:21001:21001::/nonexistent:/usr/sbin/nologin' >> "$test_dir/passwd"
    mount --bind "$test_dir/passwd" /etc/passwd
fi
printf '%s\n' 'synthetic global PAM marker' >/etc/pam.d/cockpit
pam=$(sha256sum /etc/pam.d/cockpit)
target=/usr/local/libexec/$name
refuses() { if bash "$tool" "$@" >/dev/null 2>&1; then echo 'Expected refusal' >&2; exit 1; fi; }
refuses --stage-policy
install -m 0644 "$old/$name" "$target"
bash "$tool" --stage-policy
cmp "$target" "$src/$name"
ino=$(stat -c %i "$target")
bash "$tool" --stage-policy
[[ $(stat -c %i "$target") == "$ino" && $(stat -c '%u:%g:%a:%h' "$target") == 0:0:644:1 ]]
refuses --restore-policy "$src"
cmp "$target" "$src/$name"
bash "$tool" --restore-policy "$old"
cmp "$target" "$old/$name"
bash "$tool" --restore-policy "$old"
for n in 1 2 3; do bash "$tool" --stage-policy & pids[$n]=$!; done
for pid in "${pids[@]}"; do wait "$pid"; done
cmp "$target" "$src/$name"
chmod 0666 "$target"; refuses --stage-policy; [[ $(stat -c %a "$target") == 666 ]]; chmod 0644 "$target"
ln "$target" /usr/local/libexec/link
refuses --restore-policy "$old"
rm -- /usr/local/libexec/link
mv "$target" "$target.saved"; ln -s "$target.saved" "$target"
refuses --stage-policy
[[ -L $target ]]; rm "$target"; mv "$target.saved" "$target"
echo 'unknown policy' > "$target"
refuses --stage-policy; refuses --restore-policy "$old"; refuses
grep -qx 'unknown policy' "$target"
[[ $(sha256sum /etc/pam.d/cockpit) == "$pam" && -z $(ls -A /etc/systemd/system) ]]
echo 'PASS isolated Ubuntu: fixed pair staged and restored, exact repeat, three concurrent requests, missing/foreign/hardlinked/symlinked/writable target and wrong source refused; global PAM and units preserved.'
# Verify pristine install and that the unmodified old installer recognises the restored state.
# Only systemd/dpkg status is simulated here; files, modes, Unix socket and hashes are real.
mount -t tmpfs -o mode=0755 tmpfs /run
mkdir "$test_dir/bin"
cat > "$test_dir/bin/systemctl" <<'STUB'
#!/bin/bash
case "$*" in
'--quiet is-active cockpit.socket'|'--quiet is-active cockpit.service') exit 3 ;;
'is-enabled cockpit.socket') echo masked; exit 1 ;;
'start redimo-nexus-cockpit-prepare.service'|'enable --now redimo-nexus-cockpit.socket'|'daemon-reload') exit 0 ;;
*) exit 85 ;;
esac
STUB
printf '%s\n' '#!/bin/sh' 'echo installed' > "$test_dir/bin/dpkg-query"
chmod +x "$test_dir/bin/systemctl" "$test_dir/bin/dpkg-query"
export PATH="$test_dir/bin:$PATH"
ln -s /dev/null /etc/systemd/system/cockpit.socket
python3 - <<'PY'
import os,pwd,socket
s=socket.socket(socket.AF_UNIX)
path='/run/redimo-nexus-cockpit.sock'
s.bind(path)
os.chown(path,pwd.getpwnam('nexus-console').pw_uid,0)
os.chmod(path,0o600)
PY
/usr/bin/python3 -IB "$src/cockpit_owner_sso.py" --configure-socket
rm -- "$target"
bash "$tool"
cmp "$target" "$src/$name"
bash "$tool" --restore-policy "$old"
unit=redimo-nexus-cockpit.socket
dest=/etc/systemd/system/$unit
bash "$tool" --restore-socket-unit "$old"
cmp "$dest" "$old/$unit"
bash "$tool" --stage-socket-unit
cmp "$dest" "$src/$unit"
unit_inode=$(stat -c %i "$dest")
bash "$tool" --stage-socket-unit
[[ $(stat -c %i "$dest") == "$unit_inode" ]]
refuses --restore-socket-unit "$src"
mkdir "$dest.d"
refuses --restore-socket-unit "$old"
rmdir "$dest.d"
mv "$dest" "$dest.saved"
printf 'unrecognised unit' > "$dest"
refuses --stage-socket-unit; refuses --restore-socket-unit "$old"
grep -qx 'unrecognised unit' "$dest"
mv -T "$dest.saved" "$dest"
bash "$tool" --restore-socket-unit "$old"
# Original socket mode on its next activation: no ACL is inherited by a new inode.
python3 - <<'PY'
import os,pwd,socket
path='/run/redimo-nexus-cockpit.sock'
os.unlink(path)
with socket.socket(socket.AF_UNIX) as s: s.bind(path)
os.chown(path,pwd.getpwnam('nexus-console').pw_uid,0)
os.chmod(path,0o600)
PY
bash "$old/install-cockpit-terminal.sh"
cmp "$target" "$old/$name"
[[ $(sha256sum /etc/pam.d/cockpit) == "$pam" ]]
echo 'PASS pristine installer stages current helper; original B2 installer recognises and re-installs its restored helper (system-manager commands simulated).'
