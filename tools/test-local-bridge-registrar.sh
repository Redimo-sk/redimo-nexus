#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
# Run only in a disposable Ubuntu fixture. The common bootstrap creates a private database.
set -euo pipefail
bash tools/test-manager-bootstrap.sh bridge-registrar-lifetime
