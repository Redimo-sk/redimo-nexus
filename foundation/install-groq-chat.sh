#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
dir=$(cd -- "$(dirname -- "$0")" && pwd)
exec /usr/bin/python3 -IB "$dir/install_groq_chat.py" "$@"
