#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Every mandatory ReadWritePaths entry of a shipped unit exists on a clean Ubuntu installation.

systemd sets up the mount namespace before ExecStart. A listed path that nothing creates stops the unit with
226/NAMESPACE before Python starts (found 8. 12. 2026 on the bridge launcher: /var/lib/redimo-nexus). An entry
counts as present when it is a base directory of Ubuntu, the RuntimeDirectory of a shipped unit under /run, or a
literal directory that setup-ubuntu.sh creates. Optional entries ("-" prefix) are skipped. No root, no systemd."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
F = ROOT / "foundation"
BASE = {"/home", "/tmp", "/var/tmp"}
INSTALL_BASE = "/opt/redimo-nexus"


def entries(text, key):
    out = []
    for line in text.splitlines():
        if line.startswith(key + "="):
            out += line.split("=", 1)[1].split()
    return out


def runtime_dirs(units):
    dirs = set()
    for text in units.values():
        for item in entries(text, "RuntimeDirectory"):
            dirs.add("/run/" + item)
    return dirs


def created_by_setup(setup):
    created = set()
    for line in setup.splitlines():
        if "install -d" in line or line.lstrip().startswith("for directory in"):
            for word in re.findall(r'"?(\$base/[\w./-]+|/[\w./-]+)"?', line):
                created.add(word.replace("$base", INSTALL_BASE).strip('"'))
    return created


def missing(units, setup):
    allowed = BASE | runtime_dirs(units) | created_by_setup(setup)
    problems = []
    for name, text in sorted(units.items()):
        for path in entries(text, "ReadWritePaths"):
            if path.startswith("-"):
                continue
            if path not in allowed:
                problems.append(f"{name}: ReadWritePaths={path} is created by nothing in the release")
    return problems


def main():
    units = {p.name: p.read_text(encoding="utf-8") for p in sorted(F.glob("*.service"))}
    setup = (F / "setup-ubuntu.sh").read_text(encoding="utf-8")
    # The check catches the defect it was written for.
    launcher = "redimo-nexus-bridge-launcher.service"
    mutant = dict(units)
    mutant[launcher] = re.sub(r"(?m)^ReadWritePaths=.*$", "ReadWritePaths=/home /var/lib/redimo-nexus", units[launcher])
    assert any("/var/lib/redimo-nexus" in p for p in missing(mutant, setup)), "mutant not caught"
    problems = missing(units, setup)
    if problems:
        print("\n".join(problems))
        sys.exit(1)
    print(f"PASS unit writable paths: {len(units)} units, every mandatory ReadWritePaths entry exists on a clean "
          "installation; mutant /var/lib/redimo-nexus caught")


if __name__ == "__main__":
    main()