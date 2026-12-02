#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run as root under unshare --mount --net --fork. Takes Qdrant, Python and model dir.
set -euo pipefail
[[ $# = 3 && $EUID = 0 ]]
[[ $(readlink /proc/self/ns/net) != "$(readlink /proc/1/ns/net)" ]]
[[ $(readlink /proc/self/ns/mnt) != "$(readlink /proc/1/ns/mnt)" ]]
mount --make-rprivate /
ip link set lo up
dir=$(mktemp -d)
trap 'umount /etc/group /etc/passwd; rm -rf -- "$dir"' EXIT
cat > "$dir/passwd" <<'EOT'
root:x:0:0::/:/bin/false
writer:x:53101:53101::/:/bin/false
reader:x:53102:53102::/:/bin/false
stranger:x:53103:53103::/:/bin/false
EOT
cat > "$dir/group" <<'EOT'
root:x:0:
writer:x:53101:
reader:x:53102:
stranger:x:53103:
nxv-w-11:x:53201:writer
nxv-r-11:x:53202:reader
nxv-w-22:x:53203:stranger
EOT
mount --bind "$dir/passwd" /etc/passwd
mount --bind "$dir/group" /etc/group
"$2" -B "$(dirname "$0")/check_vector_foundation.py" "$1" "$3" "$dir/group"
