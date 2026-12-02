# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Local interpretation of owner-visible attachments. No network or provider delegation."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import unicodedata

import message_uploads

LIMIT = 8192
SCOPE = "this-installation"
PDF = "/usr/bin/pdftotext"
BWRAP = "/usr/bin/bwrap"
SLOTS = threading.BoundedSemaphore(2)


class MissingAttachment(Exception):
    pass


class Conflict(Exception):
    pass


def candidate(component):
    """Use only the system's cached, authenticated Ubuntu 24.04 package metadata."""
    if component not in ("poppler-utils", "bubblewrap") or sys.platform != "linux":
        return None
    try:
        import apt
        package = apt.Cache()[component].candidate
        if not package or not re.fullmatch(r"[a-zA-Z0-9.+:~-]{1,120}", package.version):
            return None
        origins = package.origins
        # Reject the candidate if it also has an untrusted/PPA origin.
        trusted = [o for o in origins if o.archive != "now"]
        if not trusted or not all(o.trusted and o.origin == "Ubuntu" and
                                  o.archive in ("noble", "noble-updates", "noble-security") for o in trusted):
            return None
        digest = package.record.get("SHA256", "")
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            return None
        return {"source":"Ubuntu " + ", ".join(sorted({o.archive for o in trusted})),
                "version":package.version, "architecture":package.architecture, "package_sha256":digest,
                "download_bytes":package.size,"installed_bytes":package.installed_size}
    except (ImportError, KeyError, OSError, SystemError, ValueError):
        return None


def pdf_text(data):
    # Expose executable, runtime libraries and public PDF tables only; no host files or network.
    command = ["/usr/bin/prlimit", "--cpu=3", "--as=402653184", "--fsize=131072", "--nofile=64", "--",
               BWRAP, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
               "--clearenv", "--setenv", "LC_ALL", "C", "--dir", "/usr", "--dir", "/usr/bin",
               "--ro-bind", PDF, PDF, "--ro-bind", "/usr/lib", "/usr/lib", "--symlink", "usr/lib", "/lib"]
    if Path("/usr/lib64").is_dir():
        command.extend(["--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/lib64", "/lib64"])
    if Path("/usr/share/poppler").is_dir():
        command.extend(["--dir", "/usr/share", "--ro-bind", "/usr/share/poppler", "/usr/share/poppler"])
    command.extend(["--dev", "/dev", "--tmpfs", "/tmp", "--remount-ro", "/", "--", PDF,
                    "-f", "1", "-l", "10", "-enc", "UTF-8", "-", "-"])
    if not SLOTS.acquire(blocking=False):
        return {"status":"busy"}
    try:
        with os.fdopen(os.memfd_create("nexus-reader", os.MFD_CLOEXEC), "w+b") as output:
            result = subprocess.run(command, input=data, stdout=output, stderr=subprocess.DEVNULL,
                                    timeout=6, check=False, env={"PATH":"/usr/bin:/bin"})
            if result.returncode:
                return {"status":"unreadable"}
            output.seek(0)
            text = output.read(131072).decode("utf-8").replace("\f", "\n").strip()
            if not text:
                return {"status":"no_text"}
            return {"status":"readable", "preview":text[:LIMIT], "truncated":len(text)>LIMIT, "page_limit":10}
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return {"status":"unreadable"}
    finally:
        SLOTS.release()


def identify(data):
    if re.match(br"%PDF-(?:1[.][0-9]|2[.]0)(?:\s|$)", data):
        return "pdf", None
    for sig, fmt in ((b"\x89PNG\r\n\x1a\n","png"),(b"\xff\xd8\xff","jpeg"),
                     (b"GIF87a","gif"),(b"GIF89a","gif"),(b"PK\x03\x04","zip"),
                     (b"PK\x05\x06","zip"),(b"\x7fELF","elf")):
        if data.startswith(sig):
            return fmt, None
    try:
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = data.decode(encoding)
    except UnicodeError:
        return "unknown", None
    if not text or any(unicodedata.category(c) in ("Cc", "Cs") and c not in "\r\n\t" for c in text):
        return "unknown", None
    return "text", text


def analyse(ident, data):
    fmt, text = identify(data)
    result = {"id":ident, "format":fmt}
    if text is not None:
        return {**result, "status":"readable", "preview":text[:LIMIT], "truncated":len(text)>LIMIT}
    component = None
    if fmt == "pdf" and sys.platform == "linux":
        if not os.access(PDF, os.X_OK):
            component = "poppler-utils"
        elif not os.access(BWRAP, os.X_OK):
            component = "bubblewrap"
        elif os.access("/usr/bin/prlimit",os.X_OK):
            return {**result, **pdf_text(data)}
    origin = candidate(component) if component else None
    if origin:
        source, version = origin["source"], origin["version"]
        action, status = "install", "reader_required"
    else:
        action, status, component, source, version = "identify", "identification_required", None, None, None
    spec = {"action":action,"component":component,"source":source,"version":version,"scope":SCOPE}
    if origin:
        spec.update(origin)
    fingerprint = hashlib.sha256(data).hexdigest()
    serialized = json.dumps([ident, fingerprint, fmt, spec], sort_keys=True, separators=(",",":")).encode()
    ticket = hashlib.sha256(serialized).hexdigest()
    return {**result,"status":status,"request":{"id":ticket, **spec, "decision":"pending"}}


def sqlite_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS attachment_reader_request(
        id TEXT PRIMARY KEY NOT NULL, attachment_id INTEGER NOT NULL REFERENCES message_upload(id),
        specification TEXT NOT NULL, decision TEXT NOT NULL DEFAULT 'pending'
        CHECK(decision IN ('pending','approved','declined')), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        decided_at TEXT)""")


def route(store, db, path, body):
    deciding = path == "/attachment/decision"
    keys = {"id","request_id","decision"} if deciding else {"id"}
    if set(body) != keys or type(body.get("id")) is not int or not 1<=body["id"]<=2**63-1:
        raise ValueError("invalid_request")
    if deciding and (body["decision"] not in ("approved","declined") or
                     not isinstance(body["request_id"],str) or not re.fullmatch(r"[0-9a-f]{64}",body["request_id"])):
        raise ValueError("invalid_decision")
    ident = body["id"]
    row = store.attachment(ident) if store else message_uploads.sqlite_file(db, ident)
    if row is None:
        raise MissingAttachment()
    result = analyse(ident, bytes(row["content"]))
    req = result.get("request")
    if deciding and (not req or req["id"] != body["request_id"]):
        raise Conflict()
    if not req:
        return result
    specification = json.dumps({k:v for k,v in req.items() if k not in ("id","decision")},sort_keys=True)
    desired = body.get("decision","pending")
    if store:
        with store.cursor() as cur:
            cur.execute("CALL owner_reader_request(%s,%s,%s,%s)",(ident,req["id"],specification,desired))
            record = cur.fetchone()
            while cur.nextset():
                pass
            if not record:
                raise Conflict()
            req["decision"] = record["decision"]
    else:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not deciding:
                db.execute("INSERT INTO attachment_reader_request(id,attachment_id,specification) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",
                           (req["id"],ident,specification))
            prior = db.execute("SELECT decision,specification FROM attachment_reader_request WHERE id=? AND attachment_id=?",
                               (req["id"],ident)).fetchone()
            if not prior or prior["specification"]!=specification or deciding and prior["decision"] not in ("pending",desired):
                raise Conflict()
            if deciding and prior["decision"]=="pending":
                db.execute("UPDATE attachment_reader_request SET decision=?,decided_at=CURRENT_TIMESTAMP WHERE id=?",
                           (desired,req["id"]))
            req["decision"] = desired if deciding else prior["decision"]
    if req["decision"] == "approved":
        if req["action"] == "install":
            req["next_state"] = "awaiting_installation_gateway"
            # Portable review data. A change gateway must check live consent and package metadata again.
            result["change_plan"] = {
                "schema":"nexus-reader-change/v1", "request_id":req["id"], "scope":req["scope"],
                "state":req["next_state"], "package":{k:req[k] for k in (
                    "component","source","version","architecture","package_sha256")},
                "impact":{"package_download_bytes":req["download_bytes"],
                          "package_installed_bytes":req["installed_bytes"],
                          "dependencies":"estimate_at_gateway", "requires_administrator":True},
                "before_change":["recheck_live_approval_and_pinned_package","review_dependencies_and_prepare_rollback"],
                "after_change":["check_installed_package_identity","repeat_local_attachment_inspection"],
                "attachment_id":ident}
        else:
            req["next_state"] = "awaiting_reader_identification"
    elif req["decision"] == "declined":
        req["next_state"] = "declined"
    else:
        req["next_state"] = "awaiting_owner_decision"
    return result
