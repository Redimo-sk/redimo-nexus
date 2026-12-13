#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Offline installer test. Arguments: foundation ZIP and the directory containing
# gemini-cli-bundle.zip and node-v24.23.0-linux-x64.tar.xz. Never uses the host HOME.
set -euo pipefail
export PATH=/usr/bin:/bin
if [[ $1 != --inner ]]; then
    [[ $# = 2 && $EUID != 0 ]]
    root=$(mktemp -d /tmp/gemini-install.XXXXXXXX)
    trap 'rmdir "$root"' EXIT
    env -i PATH="$PATH" LANG=C.UTF-8 ORIGINAL_NET="$(readlink /proc/self/ns/net)" \
        unshare --user --map-root-user --mount --net --propagation private \
        /bin/bash "$0" --inner "$root" "$(realpath -e "$1")" "$(realpath -e "$2")"
    exit
fi
[[ $EUID = 0 && $(readlink /proc/self/ns/net) != "${ORIGINAL_NET:?}" ]]
[[ $(awk 'NR==1 {print $2,$3}' /proc/self/uid_map) =~ ^[1-9][0-9]*" 1"$ ]]
root=$2
[[ $root =~ ^/tmp/gemini-install[.][a-zA-Z0-9]{8}$ ]]
mount -i -t tmpfs -o size=950m,mode=755 tmpfs "$root"
cd "$root"
mkdir -p usr etc dev proc tmp opt data mock home/user/.gemini work
for dir in bin sbin lib lib64; do ln -s "usr/$dir" "$dir"; done
mkdir -p usr/bin usr/lib usr/lib64
# Create a disposable root with no mounts of host data or devices.
for prog in bash python3 env mv cp cmp find flock stat chmod ln mktemp tar xz install dirname rm cat uname sha256sum wc unlink mkdir; do
    binary=$(type -P "$prog")
    cp -L -- "$binary" "usr/bin/$prog"
done
cp -R "/usr/lib/$(/usr/bin/python3 -IB -c 'import sys;print("python%d.%d" % sys.version_info[:2])')" usr/lib/
( cd / && { for binary in "$root"/usr/bin/* "$root"/usr/lib/python*/lib-dynload/*.so; do ldd "$binary" 2>/dev/null || true; done; } | awk '$2=="=>" && $3~/^\// {print $3} $1~/^\// {print $1}' | sort -u | while read -r lib; do
    dest="$root$lib"
    mkdir -p "$(dirname "$dest")"
    cp -L "$lib" "$dest"
done )
cp -L /usr/lib/x86_64-linux-gnu/{libstdc++.so.6,libgcc_s.so.1,libdl.so.2,libpthread.so.0,librt.so.1,libm.so.6,libutil.so.1} usr/lib/x86_64-linux-gnu/
touch dev/null
printf 'root:x:0:0:QA:/home/user:/bin/bash\n' > etc/passwd
printf 'root:x:0:\n' > etc/group
# No network or provider profile. Substitute only asset retrieval.
cp -- "$4/gemini-cli-bundle.zip" "$4/node-v24.23.0-linux-x64.tar.xz" data/
cat > mock/curl <<'SH'
#!/bin/bash
set -euo pipefail
case "${!#}" in
  bundle.zip) cp /data/gemini-cli-bundle.zip bundle.zip ;;
  node.tar.xz) cp /data/node-v24.23.0-linux-x64.tar.xz node.tar.xz ;;
  *) exit 92 ;;
esac
echo fetch >> /data/requests
SH
chmod 755 mock/curl
python3 -IB - "$3" <<'PY'
from pathlib import Path
import hashlib, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    out = Path('opt/redimo-nexus/releases') / hashlib.sha256(z.read('SHA256SUMS')).hexdigest()
    out.mkdir(parents=True)
    for name in z.namelist():
        assert name not in ('.', '..') and Path(name).name == name
        (out/name).write_bytes(z.read(name))
    Path('opt/redimo-nexus/current').symlink_to('releases/'+out.name)
PY
env -i HOME=/home/user PATH=/mock:/usr/bin:/bin LANG=C.UTF-8 /usr/sbin/chroot "$root" /bin/bash -eu <<'SH'
cd /work
release=/opt/redimo-nexus/current
app=/opt/redimo-nexus/providers/gemini-cli
defaults=$app/system-defaults.json
install() { /bin/bash "$release/install-gemini.sh"; }
verify() { /usr/bin/python3 -IB "$release/gemini_native.py" --check-installed; }
prepare() {
    /usr/bin/python3 -IB -c 'import sys; sys.path.insert(0,"/opt/redimo-nexus/current"); import provider_prepare as p; sys.exit(0 if p._install("gemini") else 1)'
}
install
verify
[[ $(stat -c '%u:%a' "$defaults") = 0:644 ]]
[[ $(wc -l < /data/requests) = 2 ]]
echo 'PASS fresh install with verified upstream artifacts'
mv /mock/curl /mock/offline-fetch
/usr/bin/python3 -IB - <<'PY'
import json, os, shlex, subprocess
from pathlib import Path
release = Path('/opt/redimo-nexus/current')
root = Path('/opt/redimo-nexus/providers/gemini-cli')
catalog = json.loads((release/'provider-access.json').read_bytes())['providers']['gemini']
commands = [m['command'] for m in catalog['methods'] if 'command' in m]
assert len(commands) == 2 and commands[0] == commands[1]
args = shlex.split(commands[0])
assert args[:5] == ['test','-r',str(root/'system-defaults.json'),'&&','/usr/bin/env']
assert args[5:] == ['GEMINI_CLI_SYSTEM_DEFAULTS_PATH='+args[2],str(root/'node'),str(root/'cli/gemini.js')]
assert not (release/'gemini-code-assist-limits.mjs').exists()
for file in ('SHA256SUMS','guide-controls.js','guide-source.html'):
    assert 'gemini-code-assist-limits.mjs' not in (release/file).read_text()
home = Path(os.environ['HOME'])/'.gemini/settings.json'
# Exercise the settings loader shipped in the pinned Google bundle without login.
module = root/'cli/chunk-COILPRHA.js'
expr = f'import {{loadSettings}} from "{module}";const s=loadSettings();console.log(JSON.stringify(s.merged.privacy.usageStatisticsEnabled));'
for user in (None, True, False, True):
    if user is not None:
        home.write_text(json.dumps({'privacy':{'usageStatisticsEnabled':user}}))
    got = subprocess.check_output(args[4:7]+['--input-type=module','-e',expr], timeout=20)
    assert got.strip() == (b'true' if user else b'false')
print('PASS two launch paths, official preference loader and user overrides')
PY
usr=$HOME/.gemini/settings.json
initial=$(sha256sum "$usr")
id=$(stat -c %i "$defaults")
install
[[ $(stat -c %i "$defaults") = "$id" ]]
mv "$defaults" /data/original
install
cmp "$defaults" /data/original
mv "$defaults" /data/second
if verify; then exit 31; fi
prepare
cmp "$defaults" /data/original
verify
echo 'PASS existing install, direct repair and managed preparation without download'
mv "$defaults" /data/third
ln -s /data/original "$defaults"
if install || prepare || verify; then exit 32; fi
[[ -L $defaults ]]
unlink "$defaults"
printf '{}\n' > "$defaults"
chmod 644 "$defaults"
if install || prepare || verify; then exit 33; fi
[[ $(cat "$defaults") = '{}' ]]
mv "$defaults" /data/unexpected
mv "$app/node" "$app/node.off"
if install || prepare || verify; then exit 34; fi
[[ ! -e $defaults ]]
mv "$app/node.off" "$app/node"
mv /data/original "$defaults"
verify
[[ $(sha256sum "$usr") = "$initial" && ! -e /etc/gemini-cli && $(wc -l < /data/requests) = 2 ]]
echo 'PASS invalid paths, foreign settings and missing node denied, HOME and host defaults preserved'
SH
