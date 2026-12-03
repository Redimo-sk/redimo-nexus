#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run tools/test-schema-migrations.sh in a throwaway container without network.
# Usage: tools/test-schema-migrations-docker.sh OLD_REF [NEW_REF]   (NEW_REF default HEAD; both are git commits)
# The image is built once from tools/foundation-test.Dockerfile (the build itself needs the package mirror).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OLD_REF=${1:?usage: $0 OLD_REF [NEW_REF]}; NEW_REF=${2:-HEAD}
IMAGE=redimo-nexus-foundation-test:24.04
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker build -q -t "$IMAGE" -f "$ROOT/tools/foundation-test.Dockerfile" "$ROOT/tools" >/dev/null
W=$(mktemp -d); trap 'rm -rf -- "$W"' EXIT
mkdir "$W/old" "$W/new"
git -C "$ROOT" -c core.autocrlf=false archive "$OLD_REF:foundation" | tar -x -C "$W/old"
git -C "$ROOT" -c core.autocrlf=false archive "$NEW_REF:foundation" | tar -x -C "$W/new"
git -C "$ROOT" -c core.autocrlf=false show "$NEW_REF:tools/test-schema-migrations.sh" > "$W/test.sh"
echo "old=$(git -C "$ROOT" rev-parse --short "$OLD_REF") new=$(git -C "$ROOT" rev-parse --short "$NEW_REF") image=$IMAGE"
docker run --rm --network none --memory 2g --cpus 2 -v "$W:/w:ro" "$IMAGE" bash /w/test.sh /w/old /w/new
