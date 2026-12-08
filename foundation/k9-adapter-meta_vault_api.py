#!/usr/bin/python3 -I
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import sys
sys.path.insert(0, '/opt/redimo-nexus/current')
from meta_k9_adapter import main
raise SystemExit(main(sys.argv[1:]))
