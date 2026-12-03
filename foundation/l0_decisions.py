# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Thin client for L0+ manager voting and owner decisions (l0-decisions.sql).

Every rule is evaluated in the database. This module only builds the canonical
content, computes the same SHA-256 fingerprint as the database and calls the
definer procedures through a DB-API cursor of the caller's own login.
"""
import hashlib
import json

KINDS = ("routine", "serious", "outage_fix", "data_loss_restore", "owner_personal")
CHOICES = ("approve", "reject", "abstain")
_ALLOWED_CONTROL = {"\n", "\t"}


class DecisionError(Exception):
    """A rule or validation refusal; ``code`` is the database error code."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _check(value, path="$"):
    # Numbers are excluded: MariaDB JSON_NORMALIZE rewrites them as doubles.
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, str):
        if any(ord(ch) < 0x20 and ch not in _ALLOWED_CONTROL for ch in value):
            raise ValueError(f"control character at {path}")
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            raise ValueError(f"surrogate at {path}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _check(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"non-string key at {path}")
            _check(key, path)
            _check(item, f"{path}.{key}")
        return
    raise ValueError(f"unsupported value at {path}: use strings, booleans, null, lists or objects")


def canonical_content(kind, production, summary, body):
    """Return the exact canonical text the database accepts and fingerprints."""
    if kind not in KINDS:
        raise ValueError("unknown kind")
    if not isinstance(production, bool) or not isinstance(summary, str) or not isinstance(body, dict):
        raise ValueError("production must be bool, summary str and body an object")
    document = {"body": body, "kind": kind, "production": production, "summary": summary}
    _check(document)
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _call(cur, procedure, args):
    try:
        cur.execute(f"CALL {procedure}({','.join(['%s'] * len(args))})", args)
        rows = cur.fetchall()
        while cur.nextset():
            pass
    except Exception as err:  # Driver-agnostic: MariaDB SIGNAL is error 1644.
        if getattr(err, "args", None) and len(err.args) > 1 and err.args[0] == 1644:
            raise DecisionError(str(err.args[1])) from None
        raise
    return [dict(row) if not isinstance(row, dict) else row for row in rows] if rows else []


def propose(cur, request_key, kind, production, summary, body, deadline_seconds):
    content = canonical_content(kind, production, summary, body)
    row = _call(cur, "l0_propose", (request_key, content, deadline_seconds))[0]
    if row["fingerprint"] != fingerprint(content):
        raise DecisionError("fingerprint_mismatch")
    return row


def revise(cur, proposal_id, expected_row_version, kind, production, summary, body, deadline_seconds):
    content = canonical_content(kind, production, summary, body)
    return _call(cur, "l0_revise", (proposal_id, expected_row_version, content, deadline_seconds))[0]


def vote(cur, proposal_id, version_no, content_fingerprint, choice, reason):
    if choice not in CHOICES:
        raise ValueError("unknown choice")
    return _call(cur, "l0_vote", (proposal_id, version_no, content_fingerprint, choice, reason))[0]


def owner_decide(cur, proposal_id, version_no, content_fingerprint, decision, reason):
    if decision not in ("approve", "reject"):
        raise ValueError("unknown decision")
    return _call(cur, "owner_l0_decide", (proposal_id, version_no, content_fingerprint, decision, reason))[0]


def execute_begin(cur, proposal_id, version_no, content_fingerprint, request_key):
    return _call(cur, "l0_execute_begin", (proposal_id, version_no, content_fingerprint, request_key))[0]


def execute_finish(cur, proposal_id, request_key, outcome, evidence_ref):
    return _call(cur, "l0_execute_finish", (proposal_id, request_key, outcome, evidence_ref))[0]


def verify(cur, proposal_id, result, evidence_sha256):
    _call(cur, "l0_verify", (proposal_id, result, evidence_sha256))


def refresh(cur):
    return _call(cur, "l0_refresh", ())[0]["awaiting_owner"]


def status(cur, proposal_id, owner=False):
    view = "owner_console_l0_decisions" if owner else "l0_manager_proposals"
    cur.execute(f"SELECT * FROM {view} WHERE proposal_id=%s", (proposal_id,))
    row = cur.fetchone()
    return dict(row) if row is not None else None


def owner_pending(cur):
    """Proposals that wait for the owner, without their full content."""
    cur.execute("""SELECT proposal_id,kind,production,summary,state,escalation_reason,current_version,
                   current_fingerprint,row_version,deadline_at,author_provider,approvals,rejections,abstentions
                   FROM owner_console_l0_decisions WHERE awaiting_owner ORDER BY deadline_at,proposal_id""")
    rows = []
    for record in cur.fetchall():
        row = dict(record)
        for key in ("proposal_id", "current_version", "row_version", "approvals", "rejections", "abstentions"):
            row[key] = int(row[key])
        row["production"] = bool(row["production"])
        row["deadline_at"] = row["deadline_at"].isoformat() if hasattr(row["deadline_at"], "isoformat") else str(row["deadline_at"])
        rows.append(row)
    return rows
