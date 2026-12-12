#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run only on a disposable Linux x86_64 QA worker with Python 3.12 and venv.
set -euo pipefail

if [[ ${1:-} != --inside ]]; then
    [[ $# == 2 && $EUID == 0 && -f $1 && $2 =~ ^[0-9a-f]{64}$ ]] || {
        echo "Usage: $0 SEALED_WHEELHOUSE.tar EXPECTED_SHA256" >&2; exit 2;
    }
    exec unshare --mount --net --fork bash "$(realpath -- "$0")" --inside "$(realpath -- "$1")" "$2"
fi
[[ $# == 3 && $EUID == 0 ]]
[[ $(stat -Lc %i /proc/self/ns/mnt) != $(stat -Lc %i /proc/1/ns/mnt) ]]
[[ $(stat -Lc %i /proc/self/ns/net) != $(stat -Lc %i /proc/1/ns/net) ]]
mount --make-rprivate /
ip link set lo up
python3 -I -c 'import socket; assert {n for _, n in socket.if_nameindex()} == {"lo"}'
mount -t tmpfs -o size=1G,mode=755 tmpfs /opt
work=$(mktemp -d /tmp/vibe-wheelhouse.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cd -- "$work"
app=$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")/../foundation
dest=/opt/redimo-nexus/providers/mistral-vibe-3.2.0
house="$work/public wheels"
mkdir "$house" empty bad home
python3 -I - "$2" "$3" "$house" <<'PY'
import hashlib, pathlib, re, shutil, sys, tarfile
archive, pin, directory = sys.argv[1:]
with open(archive, "rb") as stream:
    if hashlib.file_digest(stream, "sha256").hexdigest() != pin:
        sys.exit("Archive digest mismatch")
    stream.seek(0)
    with tarfile.open(fileobj=stream, mode="r:") as tar:
        seen = set()
        for member in tar:
            if not (member.isfile() and re.fullmatch(r"[a-zA-Z0-9._+!-]+\.whl",member.name)
                    and member.name not in seen):
                sys.exit("Invalid wheel archive member")
            seen.add(member.name)
            with tar.extractfile(member) as src, (pathlib.Path(directory)/member.name).open("xb") as dst:
                shutil.copyfileobj(src,dst)
        if len(seen) != 95:
            sys.exit("Expected the 95 locked Vibe wheels")
PY

reject() {
    if bash "$app/install-mistral.sh" "$@"; then echo 'Unexpected success' >&2; exit 1; fi
    [[ ! -e $dest ]]
    if compgen -G "/opt/redimo-nexus/providers/.vibe-3.2.0.*" >/dev/null; then exit 1; fi
}
reject --wheelhouse
reject --wheelhouse missing-directory
reject --wheelhouse empty
reject --wheelhouse empty extra
reject --unknown empty
wheel=$(find "$house" -maxdepth 1 -name 'mistral_vibe-*.whl' -print -quit)
[[ -n $wheel ]]
printf 'altered\n' >"bad/${wheel##*/}"
reject --wheelhouse bad

# The other 94 are genuine. A missing wheel must not fall through to a network source.
mv -- "$wheel" omitted.whl
reject --wheelhouse "$house"
mv -- omitted.whl "$wheel"
bash "$app/install-mistral.sh" --wheelhouse "$house"
(cd "$dest" && sha256sum --strict --quiet -c WHEEL-INSTALL.sha256)
env -i HOME="$work/home" PATH=/usr/bin:/bin LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 \
    "$dest/bin/vibe" --version | grep -Fx 'vibe 3.2.0'
python3 -IB - "$app" <<'PY'
import sys
sys.path.insert(0,sys.argv[1])
import mistral_native
if not mistral_native.installed():
    raise SystemExit("Native executable integrity failed")
PY
before=$(stat -c '%d:%i' "$dest")
bash "$app/install-mistral.sh" --wheelhouse "$house"
[[ $(stat -c '%d:%i' "$dest") == "$before" ]]
printf 'altered\n' >>"$dest/bin/vibe"
if bash "$app/install-mistral.sh" --wheelhouse "$house"; then exit 1; fi
echo 'PASS: sealed 95 wheels; only lo; bad arguments, corrupt and missing input rejected; 3.2.0 and inventory verified; repeat kept inode; damaged installation rejected.'
