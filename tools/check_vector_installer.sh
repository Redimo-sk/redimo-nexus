#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Synthetic, offline install replay with a private /opt, /run, units and group DB.
# Run in a new mount AND network namespace. The fixture directory contains
# q.tar.gz, model-fp32.onnx, tokenizer.json, and the locked public wheels/.
set -euo pipefail
[[ $# = 1 && $EUID = 0 ]]
[[ $(readlink /proc/self/ns/net) != "$(readlink /proc/1/ns/net)" ]]
[[ $(readlink /proc/self/ns/mnt) != "$(readlink /proc/1/ns/mnt)" ]]
export fixtures=$(realpath "$1")
src=$(realpath "$(dirname "$0")/../foundation")
mount --make-rprivate /
ip link set lo up
export qa=$(mktemp -d)
finish() {
    for name in gateway qdrant; do
        if [[ -f $qa/$name.pid ]]; then
            pid=$(cat "$qa/$name.pid")
            kill "$pid" 2>/dev/null || true
            for retry in {1..30}; do kill -0 "$pid" 2>/dev/null || break; sleep .1; done
        fi
    done
    umount /etc/group /etc/systemd/system /run /opt || true
    rm -rf -- "$qa"
}
trap finish EXIT
mkdir "$qa"/{units,opt,run,bin,data} "$qa/run/lock"
mount --bind "$qa/opt" /opt
mount --bind "$qa/run" /run
mount --bind "$qa/units" /etc/systemd/system
printf 'root:x:0:\nnexus-vector-clients:x:53300:\n' > "$qa/group"
mount --bind "$qa/group" /etc/group
mkdir -p /opt/redimo-nexus/releases/qa
while read -r hash file; do cp "$src/$file" /opt/redimo-nexus/releases/qa/; done < "$src/SHA256SUMS"
cp "$src/SHA256SUMS" /opt/redimo-nexus/releases/qa/
ln -s /opt/redimo-nexus/releases/qa /opt/redimo-nexus/current
export PATH="$qa/bin:$PATH"
export PIP_CONFIG_FILE="$qa/pip.conf"
printf '[global]\nno-index = true\nfind-links = %s/wheels\n' "$fixtures" > "$PIP_CONFIG_FILE"
cat > "$qa/bin/curl" <<'STUB'
#!/bin/bash
set -eu
while [[ $1 != --output ]]; do shift; done
case "$3" in
    https://github.com/qdrant/qdrant/releases/download/v1.20.3/*) file=q.tar.gz;;
    https://huggingface.co/*/onnx/model.onnx) file=model-fp32.onnx;;
    https://huggingface.co/*/tokenizer.json) file=tokenizer.json;;
    *) exit 99;;
esac
cp "$fixtures/$file" "$2"
echo "$file" >> "$qa/fetches"
STUB
cat > "$qa/start.py" <<'ACTIVATE'
import os, socket
path = "/run/redimo-nexus-vector.sock"
sock = socket.socket(socket.AF_UNIX)
sock.bind(path)
sock.listen(4)
os.dup2(sock.fileno(), 3, inheritable=True)
os.set_inheritable(3, True)
os.environ.update(LISTEN_PID=str(os.getpid()), LISTEN_FDS="1")
py = "/opt/redimo-nexus-vector/v1/venv/bin/python"
os.execv(py, [py, "-IB", "/opt/redimo-nexus/current/vector_index.py"])
ACTIVATE
cat > "$qa/bin/systemctl" <<'STUB'
#!/bin/bash
set -eu
case "$1" in
    enable)
        if [[ ! -f $qa/qdrant.pid ]]; then
            cd "$qa/data"
            QDRANT__SERVICE__HOST=127.0.0.1 /opt/redimo-nexus-vector/v1/qdrant --disable-telemetry > "$qa/q.log" 2>&1 8>&- &
            echo $! > "$qa/qdrant.pid"
            /usr/bin/curl --noproxy '*' -fsS --retry 20 --retry-delay 1 --retry-connrefused --output /dev/null http://127.0.0.1:6333/readyz
        fi;;
    start)
        if [[ ! -f $qa/gateway.pid ]]; then
            python3 "$qa/start.py" > "$qa/g.log" 2>&1 8>&- &
            echo $! > "$qa/gateway.pid"
            for round in {1..30}; do [[ -S /run/redimo-nexus-vector.sock ]] && break; sleep .1; done
        fi;;
    daemon-reload|is-active) true;;
    *) exit 98;;
esac
STUB
chmod +x "$qa"/bin/*
install=/opt/redimo-nexus/current/install-vector.sh
bash "$install" > "$qa/install.log"
bash "$install" > "$qa/repeat.log"
[[ $(wc -l < "$qa/fetches") = 3 ]]
grep -q '"stored_sections": 0' "$qa/install.log"
grep -q '"stored_sections": 0' "$qa/repeat.log"
systemd-analyze verify /etc/systemd/system/redimo-nexus-vector{.service,-gateway.service,-gateway.socket}
mv /opt/redimo-nexus-vector/v1/qdrant /opt/redimo-nexus-vector/v1/fixture-original
printf changed > /opt/redimo-nexus-vector/v1/qdrant
if bash "$install" > "$qa/corruption.log" 2>&1; then exit 1; fi
grep -q 'qdrant: FAILED' "$qa/corruption.log" || grep -q 'checksum did NOT match' "$qa/corruption.log"
echo "install+repeat OK, 3 verified downloads total, empty index twice, changed binary rejected; systemd unit verification OK"
