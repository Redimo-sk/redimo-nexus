#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Root release step (R6a-CX): the owner's bridge holder gets its own Codex object in bridge-launcher.json.

install-grok-bridge.sh calls this once unit 0087 (owner_codex_bridge_bind) is applied. With only the Grok object
the Grok launcher has no slot "<holder>+codex", so the console's Codex sign-in ends with codex_holder_not_ready
although the owner's selection is bound. The added object has the assigned shape (R2-P132), exactly
{"name", "provider": "codex", "account", "owner_state"}. Account and owner_state are copied from the holder's Grok
object: the same persistent owner state, in which the Codex profile has its own directory. The launcher reads the
Codex connection from the database ("<holder>-codex"), so this file names no connection, thread or account e-mail.
The Grok object and every other entry keep their content and order; nothing is removed.

  bridge_launcher_codex.py check|apply CONFIG HOLDER

check only reads. apply first copies the current file to CONFIG.pred-<UTC> (the backup that
prechod-grok-dynamicky.sh navrat accepts), then replaces CONFIG atomically (root:root 0644). A repeated run
changes nothing. Output: one line "codex_holder_entry added|present <holder>"; a refusal exits with 4 or 5 and
changes nothing. The running launcher reads the file only when it starts.
"""
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))


class Refused(Exception):
    """Nothing was changed."""


def codex_object(grok):
    return {"name": grok["name"], "provider": "codex", "account": grok["account"], "owner_state": grok["owner_state"]}


def plan(doc, holder):
    """The new document, or None when the holder already has its Codex object. Raises Refused."""
    if not isinstance(doc, dict) or not isinstance(doc.get("holders"), list):
        raise Refused("config_shape")
    objects = [i for i in doc["holders"] if isinstance(i, dict)]
    groks = [n for n, i in enumerate(doc["holders"]) if isinstance(i, dict) and i.get("provider") == "grok"]
    if len(groks) != 1 or doc["holders"][groks[0]].get("name") != holder:
        raise Refused("no_single_grok_holder")
    grok = doc["holders"][groks[0]]
    if type(grok.get("account")) is not int or grok["account"] < 1 or not isinstance(grok.get("owner_state"), str) \
            or not Path(grok["owner_state"]).is_absolute():
        raise Refused("grok_holder_incomplete")
    codex = [i for i in objects if i.get("provider") == "codex"]
    if any(i.get("name") != holder for i in codex) or len(codex) > 1:
        raise Refused("other_codex_holder")
    if codex:
        return None
    holders = list(doc["holders"])
    holders.insert(groks[0] + 1, codex_object(grok))
    return dict(doc, holders=holders)


def validate(doc):
    """The launcher must accept the document exactly as it will be written."""
    import nexus_bridge_launcher as launcher
    try:
        cfg = launcher.Config(doc, "grok")
    except (ValueError, KeyError, TypeError) as problem:
        raise Refused("launcher_refuses_" + str(problem)) from None
    return cfg


def read(path, owner_uid=0):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner_uid or info.st_mode & 0o022 or info.st_nlink != 1:
        raise Refused("config_unsafe")
    data = path.read_bytes()
    try:
        return data, json.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise Refused("config_json") from None


def write_private(path, data, owner_uid):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".new.")
    try:
        os.fchmod(fd, 0o644)
        if os.geteuid() == 0:
            os.fchown(fd, owner_uid, owner_uid)
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    return Path(name)


def apply(path, holder, *, owner_uid=0, now=time.gmtime):
    data, doc = read(path, owner_uid)
    new = plan(doc, holder)
    if new is None:
        validate(doc)
        return "present"
    validate(new)
    backup = path.with_name(path.name + ".pred-" + time.strftime("%Y%m%dT%H%M%SZ", now()))
    if backup.exists():
        raise Refused("backup_exists")
    write_private(path, data, owner_uid).rename(backup)
    staged = write_private(path, (json.dumps(new, separators=(",", ":")) + "\n").encode("utf-8"), owner_uid)
    current = path.read_bytes()
    if current != data:  # changed by someone else meanwhile: keep theirs, leave the staged copy for no one
        staged.unlink()
        raise Refused("config_changed")
    os.replace(staged, path)
    return "added"


def main(argv):
    if len(argv) != 4 or argv[1] not in ("check", "apply"):
        print("Usage: bridge_launcher_codex.py check|apply CONFIG HOLDER", file=sys.stderr)
        return 2
    path, holder = Path(argv[2]), argv[3]
    try:
        if argv[1] == "check":
            _, doc = read(path)
            new = plan(doc, holder)
            validate(doc if new is None else new)
            result = "present" if new is None else "would_add"
        else:
            result = apply(path, holder)
    except Refused as refused:
        print("codex_holder_entry refused %s: nothing changed" % refused, file=sys.stderr)
        return 5 if str(refused) in ("other_codex_holder", "config_changed", "backup_exists") else 4
    print("codex_holder_entry %s %s" % (result, holder))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
