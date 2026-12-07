#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Static check without root: owner access is installed only on the explicit --with-owner-access choice."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
setup = (ROOT / "foundation/setup-ubuntu.sh").read_text(encoding="utf-8").splitlines()
calls = [line for line in setup if "install-owner-access.sh" in line and not line.lstrip().startswith("#")]
assert calls == ['if [[ $owner_access = 1 ]]; then bash "$target/install-owner-access.sh" "$owner"; fi'], calls
defaults = [i for i, line in enumerate(setup) if line == "owner_access=0"]
parse = [i for i, line in enumerate(setup) if line == "        --with-owner-access) owner_access=1 ;;"]
assert len(defaults) == 1 and len(parse) == 1 and defaults[0] < parse[0], (defaults, parse)
assert not any(re.search(r"owner_access=1", line) for i, line in enumerate(setup) if i != parse[0])
assert any("--with-owner-access." in line for line in setup if line.lstrip().startswith("*) echo"))
print("PASS owner access is off by default and enabled only by --with-owner-access")
