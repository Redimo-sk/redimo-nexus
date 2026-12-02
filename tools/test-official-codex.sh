#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Usage: bash test-official-codex.sh /local/path/to/pinned/linux/codex
set -euo pipefail
binary=$(realpath "$1")
test_dir=$(cd "$(dirname "$0")" && pwd)
printf '%s  %s\n' fd23df981d9e8453e0ce40dd40017ea0d171bc46d78e47dde3ce793ee31d9d63 "$binary" | sha256sum --strict -c -
test "$(id -u)" -eq 0 || { echo "Run the fixture as root in a disposable Linux host." >&2; exit 2; }
unshare --mount --net bash -eu -c '
    mount --make-rprivate /
    mount -t tmpfs -o mode=0755 tmpfs /opt
    mkdir -p /opt/redimo-nexus/providers
    dest=/opt/redimo-nexus/providers/codex-0.173.0
    install -m 0755 "$1" "$dest"
    cd "$2/../foundation"
    python3 -B - <<PYTEST
import os
import codex_adapter as cli
assert cli.available() and cli.available()
with open(cli.BINARY,"ab") as copied:
    copied.write(b"X")
assert not cli.available()
os.truncate(cli.BINARY,os.path.getsize(cli.BINARY)-1)
assert cli.available()
PYTEST
    ip link set lo up
    setpriv --reuid=65534 --regid=65534 --clear-groups --bounding-set=-all python3 -B "$2/test-official-codex.py"
' _ "$binary" "$test_dir"