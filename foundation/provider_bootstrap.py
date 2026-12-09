# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Prepare packaged applications without accounts, prompts, model requests or billing."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

# Python -I excludes the script directory; use only the installed sibling modules.
RELEASE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(RELEASE))
import provider_prepare as native
import grokbot_bridge_probe as bridge

LOCAL_BRIDGE = bridge.BRIDGE
LOCAL_COMPONENTS = {LOCAL_BRIDGE,bridge.GATEWAY}
REQUIRED_PROVIDERS = ("codex","claude","grok","grokbot","qwen","meta","mistral","deepseek","kimi","groq","cerebras","gemini","antigravity")

REPORT = Path("/etc/redimo-nexus/provider-preparation.json")
CATALOG = json.loads((RELEASE / "provider-bootstrap.json").read_text(encoding="utf-8"))["providers"]
COMPONENTS = frozenset(c for entry in CATALOG.values() for c in entry["components"])
STATES = {"verified", "not_prepared", "unavailable", "failed", "skipped", "pending"}

# O(components) during /state. Leaf changes outside these watchpoints are
# covered by the scheduled native probes, and their previous timestamp is explicit.
WATCH = {"qwen": ("node/bin/node", "lib/cli-entry.js"), "mistral": ("bin/vibe", "lib/python3.12/site-packages/vibe/_bin/vibe-rs"),
         "groq-chat": ("app/server.py",), "mistral-chat": ("mistralai/agents/_cli.py",),
         "gemini": ("node", "cli"), "antigravity": ("agy",)}


def _generation(key):
    if key in LOCAL_COMPONENTS:
        return bridge.generation(key)
    root = Path(native.APPS[key][1])
    paths = [root]
    if key == "kimi":
        paths.append(root.parent / "device_id")
    if key == "grok":
        paths.append(Path("/etc/grok"))
    try:
        root_stat = root.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(root_stat.st_mode):
        paths.extend(root / f for f in WATCH.get(key, ()))
    rows = []
    for path in paths:
        try:
            s = root_stat if path == root else path.lstat()
            rows.append((s.st_dev, s.st_ino, s.st_mode, s.st_uid, s.st_gid, s.st_size, s.st_ctime_ns))
        except FileNotFoundError:
            rows.append(None)
    if not rows[0]:
        return None
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode("ascii")).hexdigest()


def _installed(key):
    if key in LOCAL_COMPONENTS:
        return bridge.verified(key)
    _, _, module, probe = native.APPS[key]
    # The allow-list and probes are shared with the existing socket worker.
    try:
        return bool(getattr(importlib.import_module(module), probe)())
    except (OSError, ValueError, ImportError, AttributeError):
        return False


def component(key, install, skip, *, backend=native, verify=_installed, clock=time.monotonic, sleep=time.sleep):
    if key in skip:
        return "skipped"
    if key in LOCAL_COMPONENTS:
        return "verified" if verify(key) else "not_prepared"
    if not backend.packaged(key):
        return "unavailable"
    if verify(key):
        return "verified"
    if not install:
        return "not_prepared"
    result = backend.request_install(key)
    deadline = clock() + 1500
    while result == "pending" and clock() < deadline:
        sleep(1)
        result = backend.status(key)
    if result in ("pending", "unavailable"):
        return result
    return "verified" if result == "available" and verify(key) else "failed"


def assemble(values, observed_at):
    result = {}
    for key, entry in CATALOG.items():
        states = {c: values[c] for c in entry["components"]}
        distinct = set(states.values())
        if key == "grokbot" and bridge.installed_result()=="failed":
            state, reason = "failed", "installation_or_verification_failed"
        elif key == "grokbot" and states.get(bridge.GATEWAY) != "verified" and states.get(LOCAL_BRIDGE) == "verified" and bridge.installed_result()=="customer_https_origin_required":
            # The owner step (public HTTPS address) keeps the reason the agent wizard already explains.
            state, reason = "partial", "external_gateway_required"
        elif key == "grokbot" and bridge.installed_result()=="manual_gateway_kept":
            state, reason = "unavailable", "manual_gateway_kept"
        elif entry["prerequisite"]:
            state, reason = ("partial" if "verified" in distinct else "unavailable"), entry["prerequisite"]
        elif distinct == {"verified"}:
            state, reason = "verified", None
        elif "verified" in distinct:
            state, reason = "partial", "components_incomplete"
        else:
            state = next(v for v in ("failed", "pending", "unavailable", "not_prepared", "skipped") if v in distinct)
            reason = {"failed": "installation_or_verification_failed", "pending": "worker_pending",
                      "unavailable": "component_or_worker_unavailable", "not_prepared": "no_current_verification",
                      "skipped": "explicitly_skipped"}[state]
        result[key] = {"state": state, "reason": reason, "components": states}
    coverage = completeness(result)
    return {"schema_version": 1, "release": RELEASE.name, "observed_at": observed_at, "providers": result, "coverage": coverage}


def completeness(rows):
    def confirmed(key):
        row = rows.get(key, {})
        parts = row.get("components", {})
        return (row.get("state") == "verified" and row.get("reason") is None and bool(parts) and
                all(value == "verified" for value in parts.values()) and
                set(parts) == set(CATALOG.get(key, {}).get("components", ())))
    missing = [key for key in REQUIRED_PROVIDERS if not confirmed(key)]
    skipped = [key for key in missing if rows.get(key,{}).get("state") == "skipped"]
    manifest_matches = set(rows) == set(REQUIRED_PROVIDERS)
    return {"outcome": "complete" if manifest_matches and not missing else "incomplete",
            "total": len(REQUIRED_PROVIDERS), "verified": len(REQUIRED_PROVIDERS)-len(missing),
            "incomplete": missing, "skipped": skipped, "manifest_matches": manifest_matches}


def outcome(report, required):
    values = {k:v for row in report["providers"].values() for k,v in row["components"].items()}
    if any(values.get(k) != "verified" for k in required):
        return 3
    return 0 if report["coverage"]["outcome"] == "complete" else 4


def _baseline():
    return assemble({c: "not_prepared" if c in LOCAL_COMPONENTS or native.packaged(c) else "unavailable" for c in COMPONENTS}, None)


def snapshot():
    """Cheap non-installing projection of the last completed run for this exact release."""
    try:
        info = REPORT.lstat()
        if info.st_uid or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode) or info.st_size > 32768:
            return _baseline()
        raw = json.loads(REPORT.read_text(encoding="utf-8"))
        stamp = raw["observed_at"]
        if (raw.get("schema_version") != 1 or raw.get("release") != RELEASE.name or
                not isinstance(stamp, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z", stamp)):
            return _baseline()
        age = (datetime.now(timezone.utc) - datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds()
        if not 0 <= age < 26 * 3600:
            return _baseline()
        values = {c: raw["providers"][p]["components"][c] for p, spec in CATALOG.items() for c in spec["components"]}
        if not all(v in STATES for v in values.values()):
            return _baseline()
        for key in values:
            if values[key] == "verified":
                old = raw["generations"].get(key)
                if (key not in LOCAL_COMPONENTS and key not in native.APPS) or not old or old != _generation(key):
                    values[key] = "not_prepared"
        # Never pass free-form fields from a file into the portal.
        return assemble(values, stamp)
    except (OSError, ValueError, KeyError, TypeError):
        return _baseline()


def run(install=True, skip=(), *, sleep=time.sleep):
    values, generations = {}, {}

    def checked(key):
        before = _generation(key)
        if before and _installed(key) and _generation(key) == before:
            generations[key] = before
            return True
        return False
    for spec in CATALOG.values():
        for key in spec["components"]:
            if key not in values:
                try:
                    values[key] = component(key, install, skip, verify=checked, sleep=sleep)
                except Exception:
                    # A broken optional package must not halt verification of its neighbours.
                    values[key] = "failed"
    report = assemble(values, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    report["generations"] = generations
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "check", "status", "summary", "gate"])
    parser.add_argument("--skip", choices=sorted(COMPONENTS), action="append", default=[])
    parser.add_argument("--require", choices=sorted(COMPONENTS), action="append", default=[])
    args = parser.parse_args()
    if args.command == "prepare":
        import pwd
        if os.geteuid() != pwd.getpwnam("nexus-console").pw_uid:
            parser.error("prepare requires the existing nexus-console socket identity")
    if args.command in ("status", "summary", "gate"):
        report = snapshot()
    else:
        report = run(args.command == "prepare", set(args.skip))
    if args.command == "summary":
        coverage = report["coverage"]
        print(f"providers={coverage['outcome']} verified={coverage['verified']}/{coverage['total']}")
        for key, row in report["providers"].items():
            print(f"{key}: {row['state']}" + (f" ({row['reason']})" if row['reason'] else ""))
    else:
        print(json.dumps(report, sort_keys=True))
    return outcome(report, args.require) if args.command in ("prepare", "check", "gate") or args.require else 0


if __name__ == "__main__":
    sys.exit(main())
