#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
version=0.173.0
archive_hash=9f2e6e3cc1979d74c262aab702db9c1140d3c7480594e7bc02955544ccd24619
binary_hash=fd23df981d9e8453e0ce40dd40017ea0d171bc46d78e47dde3ce793ee31d9d63
name=codex-x86_64-unknown-linux-musl
dest=/opt/redimo-nexus/providers/codex-$version
[[ $(uname -m) == x86_64 ]] || exit 1
if [[ -f $dest ]]; then
    printf '%s  %s\n' "$binary_hash" "$dest" | sha256sum --strict -c -
    exit
fi
install -d -m 0755 /opt/redimo-nexus/providers
tmp=$(mktemp -d /opt/redimo-nexus/providers/.codex.XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
python3 - "$version" "$name" <<'PY'
import shutil
import sys
import urllib.request
version, name = sys.argv[1:]
url = f"https://github.com/openai/codex/releases/download/rust-v{version}/{name}.tar.gz"
with urllib.request.urlopen(url, timeout=90) as remote, open("package.tar.gz", "xb") as local:
    shutil.copyfileobj(remote, local)
PY
printf '%s  package.tar.gz\n' "$archive_hash" | sha256sum --strict -c -
tar -xzOf package.tar.gz "$name" >binary
printf '%s  binary\n' "$binary_hash" | sha256sum --strict -c -
chmod 0755 binary
[[ $(./binary --version) = "codex-cli $version" ]]
mv -T binary "$dest"
