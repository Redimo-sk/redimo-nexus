#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
set -euo pipefail
dir=$(cd -- "$(dirname -- "$0")" && pwd)
exec /usr/bin/python3 -IB "$dir/install_groq_chat.py" "$@"
