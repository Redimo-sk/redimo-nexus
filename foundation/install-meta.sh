#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
set -euo pipefail
exec /usr/bin/python3 -I "$(dirname -- "$0")/meta_native.py" --install "$@"
