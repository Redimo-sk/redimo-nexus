# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Invented v2 responses for the loopback test server. Never used in the live module."""

AGENT = "fixture-reader"
MAILBOX = "fixture-box"
MESSAGE_ID = 41
SECOND_ID = 42
REVISION = "a" * 16
DIGEST = "b" * 64
STAMP = "2025-01-02T03:04:05Z"
FIRST_BODY = "First paragraph.\n"
SECOND_BODY = "Second paragraph with <img> as plain text."
BODY = FIRST_BODY + SECOND_BODY


def payload(endpoint, params):
    common = {"agent": AGENT, "trust_boundary": {"action_authority": "none"}}
    if endpoint == "mailboxes":
        return dict(common, mailboxes=[{
            "mailbox": MAILBOX,
            "last_success_at": STAMP,
            "consecutive_failures": 0,
            "last_skipped_count": None,
        }])
    if endpoint == "drafts":
        return {"agent": AGENT, "items": [{"status": "pending_approval", "created_at": STAMP}]}
    scoped = dict(common, mailbox=params["mailbox"])
    scoped["masking"] = {"mode": "enforce", "applied": True, "view_revision": REVISION}
    if endpoint == "list":
        after_id, limit = int(params["after_id"]), int(params["limit"])
        entries = [
            {"id": MESSAGE_ID, "subject": "Synthetic report", "received_at": STAMP},
            {"id": SECOND_ID, "subject": "Synthetic follow-up", "received_at": None},
        ]
        remaining = [entry for entry in entries if entry["id"] > after_id]
        return dict(scoped, items=remaining[:limit],
                    next_after_id=remaining[limit - 1]["id"] if len(remaining) > limit else None)
    if endpoint == "attachments":
        return dict(scoped, id=int(params["id"]), attachments=[
            {"attachment_id": 1, "filename": "fixture.txt", "size_bytes": 18},
        ])
    if endpoint == "body":
        offset = int(params["offset"])
        complete = offset != 0
        return dict(scoped, id=int(params["id"]), offset=offset, complete=complete,
                    total_characters=len(BODY), archive_raw_sha256=DIGEST,
                    body_text=SECOND_BODY if complete else FIRST_BODY,
                    next_offset=None if complete else len(FIRST_BODY))
    raise ValueError("unknown synthetic operation")
