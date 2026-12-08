#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Static aid: every mandatory ReadWritePaths entry of a shipped unit falls under one of the enumerated cases below.

systemd sets up the mount namespace before ExecStart. A listed path that nothing creates stops the unit with
226/NAMESPACE before Python starts (found 8. 12. 2026 on the bridge launcher: /var/lib/redimo-nexus).

Supported cases, nothing else counts (an entry outside them fails the test and needs a new, reviewed case):
  1. a base directory of Ubuntu: /home, /tmp, /var/tmp;
  2. /run/<X> where X is a RuntimeDirectory of the same unit (systemd creates it before the namespace);
  3. /run/<X> where X is a RuntimeDirectory of another shipped unit that this unit orders after and depends on
     (After= and Requires= or BindsTo= naming it) and that stays up while it runs (not Type=oneshot unless
     RemainAfterExit=yes): the dependency starts it first and stops this unit with it;
  4. a literal directory that an active command of setup-ubuntu.sh creates: "install -d <dir>" (also through a
     variable assigned exactly one literal path, e.g. config=/etc/redimo-nexus; install -d "$config") or a
     "for directory in <dirs>; do" loop whose body runs install -d "$directory". Comments (whole lines and the
     tail after an unquoted "#") never count.
Optional entries ("-" prefix) are skipped. No root, no systemd. Negative examples below keep the cases narrow.

What a PASS shows: the unit files and the text of setup-ubuntu.sh match the enumerated cases and the mutant and the
negative examples are caught. It does not show that a directory exists on a running system.
Known limitation T3 (review 8426c075, 8. 12. 2026): case 4 reads the installer as text and does not execute it.
  - a path that appears on the same line after "install -d" only in a message (for example an echo after ";") is
    counted as created;
  - a path created only in an optional or conditional branch is counted as created even if the branch does not run.
Proof that a unit really starts is the first start in a clean template (workshop) and the start on the target
system, not this test. A new installer form outside the four cases needs such a proof and a new reviewed case."""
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


def release_name(ref):
    """redimo-nexus-pty@%i.service and redimo-nexus-pty@.service are released as redimo-nexus-pty.service."""
    return re.sub(r"@(%i)?(?=\.)", "", ref)


def own_runtime(text):
    return {"/run/" + item for item in entries(text, "RuntimeDirectory")}


def stays_up(text):
    kind = (entries(text, "Type") or ["simple"])[-1]
    return kind != "oneshot" or (entries(text, "RemainAfterExit") or ["no"])[-1] in ("yes", "true", "1", "on")


def provided_by_dependency(name, units, path):
    text = units[name]
    after = {release_name(r) for r in entries(text, "After")}
    needs = {release_name(r) for r in entries(text, "Requires") + entries(text, "BindsTo")}
    for dep in sorted(after & needs):
        other = units.get(dep)
        if other is not None and dep != name and path in own_runtime(other) and stays_up(other):
            return dep
    return None


def active(line):
    """The command part of a shell line: no comment line, no unquoted # tail."""
    out, quote = [], None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            break
        out.append(ch)
    return "".join(out).strip()


def literal_dirs(words):
    found = set()
    for word in re.findall(r'"?(\$base/[\w./-]+|/[\w./-]+)"?', words):
        found.add(word.replace("$base", INSTALL_BASE).strip('"'))
    return found


def literal_vars(lines):
    """Top-level NAME=/literal/path assignments (no expansion inside the value)."""
    out = {}
    for line in lines:
        m = re.fullmatch(r"([a-z_][a-z0-9_]*)=(/[\w./-]+)", line)
        if m:
            out[m.group(1)] = out.get(m.group(1), m.group(2)) if out.get(m.group(1), m.group(2)) == m.group(2) else None
    return {k: v for k, v in out.items() if v}


def created_by_setup(setup):
    lines = [active(line) for line in setup.splitlines()]
    names = literal_vars(lines)
    created = set()
    for i, line in enumerate(lines):
        m = re.search(r"(?:^|[;&|]\s*)install\s+-d\s+(.*)$", line)
        if m and "$directory" not in m.group(1):
            args = re.sub(r'"?\$\{?([a-z_][a-z0-9_]*)\}?"?', lambda v: names.get(v.group(1), v.group(0)), m.group(1))
            created |= literal_dirs(re.sub(r"(?:^|\s)-[ogm]\s+\S+", " ", args))
        m = re.match(r"for directory in (.*?);\s*do\b(.*)$", line)
        if m:
            body = [m.group(2)]
            for later in lines[i + 1:]:
                if re.match(r"done\b", later):
                    break
                body.append(later)
            if any(re.search(r'install\s+-d\b.*"\$directory"', b) for b in body):
                created |= literal_dirs(m.group(1))
    return created


def missing(units, setup):
    from_setup = created_by_setup(setup)
    problems = []
    for name, text in sorted(units.items()):
        for path in entries(text, "ReadWritePaths"):
            if path.startswith("-"):
                continue
            if path in BASE or path in own_runtime(text) or path in from_setup:
                continue
            if provided_by_dependency(name, units, path):
                continue
            problems.append(f"{name}: ReadWritePaths={path} is created by nothing that runs before the unit")
    return problems


def mutate(units, name, pattern, repl):
    changed = dict(units)
    changed[name] = re.sub(pattern, repl, units[name], flags=re.M)
    assert changed[name] != units[name], f"mutation of {name} changed nothing"
    return changed


def main():
    units = {p.name: p.read_text(encoding="utf-8") for p in sorted(F.glob("*.service"))}
    setup = (F / "setup-ubuntu.sh").read_text(encoding="utf-8")
    launcher = "redimo-nexus-bridge-launcher.service"
    rw = r"^ReadWritePaths=.*$"
    caught = lambda us, s, path: any(path in p for p in missing(us, s))
    # The defect the check was written for.
    assert caught(mutate(units, launcher, rw, "ReadWritePaths=/home /var/lib/redimo-nexus"), setup,
                  "/var/lib/redimo-nexus"), "mutant /var/lib/redimo-nexus not caught"
    # Negative 1: the path is only the RuntimeDirectory of another unit that the launcher neither needs nor follows.
    assert "/run/redimo-nexus-cockpit" in own_runtime(units["redimo-nexus-cockpit-prepare.service"])
    assert caught(mutate(units, launcher, rw, "ReadWritePaths=/home /run/redimo-nexus-cockpit"), setup,
                  "/run/redimo-nexus-cockpit"), "RuntimeDirectory of an unrelated unit accepted"
    # Negative 2: the path is created only in a comment of the installer (whole line and unquoted tail).
    commented = setup + "\n# install -d /var/lib/redimo-nexus\ntrue  # install -d /var/lib/redimo-nexus\n"
    assert caught(mutate(units, launcher, rw, "ReadWritePaths=/home /var/lib/redimo-nexus"), commented,
                  "/var/lib/redimo-nexus"), "directory created only in a comment accepted"
    # Negative 4: a variable assigned twice with different paths is not a literal directory.
    twice = setup + "\nconfig_dup=/var/lib/redimo-nexus\nconfig_dup=/var/lib/other\ninstall -d \"$config_dup\"\n"
    assert caught(mutate(units, launcher, rw, "ReadWritePaths=/home /var/lib/redimo-nexus"), twice,
                  "/var/lib/redimo-nexus"), "directory from an ambiguous variable accepted"
    # Negative 3: a dependency's RuntimeDirectory without ordering does not count (pty-control after pty@).
    control = "redimo-nexus-pty-control.service"
    assert caught(mutate(units, control, r"^After=.*\n", ""), setup, "/run/redimo-nexus-pty/%i"), \
        "RuntimeDirectory of a dependency without After= accepted"
    # The real case 3 is accepted only through the dependency rule.
    assert provided_by_dependency(control, units, "/run/redimo-nexus-pty/%i") == "redimo-nexus-pty.service"
    problems = missing(units, setup)
    if problems:
        print("\n".join(problems))
        sys.exit(1)
    print(f"PASS unit writable paths (static aid): {len(units)} units, every mandatory ReadWritePaths entry matches "
          "one of the 4 enumerated cases; mutant /var/lib/redimo-nexus and 4 negative examples caught. "
          "Not a proof that a directory exists on a running system (known limitation T3: text, not execution).")


if __name__ == "__main__":
    main()