#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
umask 022
src=$(cd -- "$(dirname -- "$0")" && pwd -P)
base=/opt/redimo-nexus-vector
dest=$base/v1
source /etc/os-release
[[ $ID = ubuntu && $VERSION_ID = 24.04 && $(uname -m) = x86_64 && $EUID = 0 ]]
[[ $(readlink -e /opt/redimo-nexus/current) = "$src" ]]
(cd "$src" && sha256sum --strict -c SHA256SUMS >/dev/null)
exec 8>/run/lock/redimo-nexus-vector-install.lock
flock -x 8
units=(redimo-nexus-vector.service redimo-nexus-vector-gateway.service redimo-nexus-vector-gateway.socket)
for unit in "${units[@]}"; do
    path=/etc/systemd/system/$unit
    [[ ! -L $path && ( ! -e $path || -f $path ) ]]
    [[ ! -e $path ]] || cmp "$src/$unit" "$path"
done
[[ ! -L $base && ! -L $dest ]]
if [[ ! -e $base ]]; then install -d -m 0755 "$base"; fi
[[ -d $base && $(stat -c '%u:%a' "$base") = 0:755 ]]
if [[ ! -e $dest ]]; then
    stage=$(mktemp -d "$base/.install.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
    bin_url=https://github.com/qdrant/qdrant/releases/download/v1.20.3/qdrant-x86_64-unknown-linux-musl.tar.gz
    model_url=https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42
    fetch() {
        curl --disable --proto '=https' --proto-redir '=https' -fLsS --retry 2 --max-time 900 --output "$stage/$2" "$1"
        (cd "$stage" && printf '%s  %s\n' "$3" "$2" | sha256sum --strict -c - >/dev/null)
    }
    fetch "$bin_url" qdrant.tar.gz 3d0dc4b50492afa37fb4657a605211e86c8e4c9ba53f31161f72ed5c60fc24a2
    tar -xzOf "$stage/qdrant.tar.gz" qdrant > "$stage/qdrant"
    (cd "$stage" && echo '187d400460e8130fb2be4955dd4c12c88925052e18247f6e8cb29c300d5ea360  qdrant' | sha256sum --strict -c - >/dev/null)
    rm "$stage/qdrant.tar.gz"
    chmod 0755 "$stage/qdrant"
    fetch "$model_url/onnx/model.onnx" model.onnx 10f7a088420252b26caf819236ca2c9d2987afd0fc06fec7553b542a5655a05a
    fetch "$model_url/tokenizer.json" tokenizer.json 2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8
    /usr/bin/python3 -Im venv "$stage/venv"
    "$stage/venv/bin/python" -Im pip --isolated install --no-cache-dir --disable-pip-version-check --no-compile \
        --index-url https://pypi.org/simple --require-hashes --only-binary=:all: -r "$src/vector-runtime.lock"
    "$stage/venv/bin/python" -IB -c 'import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); from vector_index import LocalEncoder; assert len(LocalEncoder(Path(sys.argv[2])).encode("Nexus")) == 384' "$src" "$stage"
    (cd "$stage" && find . -type f ! -name seal.sha256 -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > seal.sha256)
    chmod 0755 "$stage"
    mv -T -- "$stage" "$dest"
    trap - EXIT
fi
[[ -d $dest && $(stat -c '%u:%a' "$dest") = 0:755 && -f $dest/seal.sha256 ]]
(cd "$dest" && sha256sum --strict -c seal.sha256 >/dev/null)
getent group nexus-vector-clients >/dev/null || groupadd --system nexus-vector-clients
for unit in "${units[@]}"; do
    if [[ ! -e /etc/systemd/system/$unit ]]; then install -m 0644 "$src/$unit" "/etc/systemd/system/$unit"; fi
done
systemctl daemon-reload
systemctl enable --now redimo-nexus-vector.service redimo-nexus-vector-gateway.socket
systemctl start redimo-nexus-vector-gateway.service
systemctl is-active --quiet redimo-nexus-vector-gateway.service
printf '%s\n' '{"op":"health"}' | /usr/bin/python3 -IB "$src/vector_client.py"
