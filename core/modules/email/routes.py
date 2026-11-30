# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Live reads and projection of v2 data onto the public, masked API."""
import datetime as dt
import hmac
import json
import re

from . import masking
from .gateway import Gateway
from .shapes import CONFIGURATION, GATEWAY, OUTBOX
from .waiting import Unavailable, unavailable


MAX_ID = 10**18 - 1
BODY_PAGE_CHARS = 32000
MAX_BODY_PAGES = 256
# Leave room for the core envelope in the console proxy's 5,000,000-byte response limit.
MAX_BODY_JSON_BYTES = 4_900_000
MAILBOX_KEY = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"[0-9a-f]{16}")
DIGEST = re.compile(r"[0-9a-f]{64}")
STATUS = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAILBOX = {"mailbox": ("text:64", "opaque mailbox key from the authorized mailbox list")}
LIMIT = {"limit": ("int:1:100", "maximum number of items per request")}


def source_time(value):
    if (not isinstance(value, str) or len(value) < 19 or value[10] not in "T "
            or value[4] != "-" or value[7] != "-" or value[13] != ":" or value[16] != ":"):
        return None
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        stamp = dt.datetime.fromisoformat(value)
        # The archive and outbox publish UTC, including their timestamps without an explicit offset.
        return stamp.astimezone(dt.timezone.utc).replace(tzinfo=None) if stamp.tzinfo else stamp
    except (ValueError, OverflowError):
        return None


def count(value):
    return value if type(value) is int and 0 <= value <= MAX_ID else None


def rows(data, key):
    result = data.get(key)
    if not isinstance(result, list) or any(not isinstance(row, dict) for row in result):
        raise Unavailable("email_invalid_response")
    return result


def mailbox_ids(discovery):
    granted = {}
    for row in rows(discovery, "mailboxes"):
        ident = row.get("mailbox")
        if (not isinstance(ident, str) or not ident or len(ident) > 320
                or any(ch.isspace() or ord(ch) < 32 or 0xd800 <= ord(ch) <= 0xdfff for ch in ident)
                or ident in granted):
            raise Unavailable("email_invalid_response")
        granted[ident] = row
    return granted


def mask_revision(data):
    proof = data.get("masking")
    if not isinstance(proof, dict) or proof.get("mode") != "enforce" or proof.get("applied") is not True or proof.get("withheld") is not None:
        return None
    revision = proof.get("view_revision")
    return revision if isinstance(revision, str) and REVISION.fullmatch(revision) else None


def body_text(gateway, mailbox, message_id):
    offset, revision, digest, expected_total = 0, None, None, None
    chunks = []
    for _ in range(MAX_BODY_PAGES):
        params = {"mailbox": mailbox, "id": message_id, "offset": offset}
        if revision is not None:
            params["view_revision"] = revision
        data = gateway.get("body", **params)
        page_revision = mask_revision(data)
        if page_revision is None:
            raise Unavailable("email_masking_required")
        page_digest = data.get("archive_raw_sha256")
        if (not isinstance(page_digest, str) or not DIGEST.fullmatch(page_digest)
                or revision is not None and (page_revision != revision or page_digest != digest)):
            raise Unavailable("email_integrity_conflict")
        revision, digest = page_revision, page_digest
        part, complete, next_offset = data.get("body_text"), data.get("complete"), data.get("next_offset")
        if (not isinstance(part, str) or len(part) > BODY_PAGE_CHARS or type(complete) is not bool
                or type(data.get("offset")) is not int or data["offset"] != offset
                or any(0xd800 <= ord(ch) <= 0xdfff for ch in part)):
            raise Unavailable("email_invalid_response")
        chunks.append(part)
        end = offset + len(part)
        total = data.get("total_characters")
        if total is not None:
            if type(total) is not int or expected_total is not None and total != expected_total:
                raise Unavailable("email_integrity_conflict")
            expected_total = total
        if expected_total is not None and (expected_total < end or complete != (expected_total == end)):
            raise Unavailable("email_integrity_conflict")
        if complete:
            if "next_offset" not in data or next_offset is not None:
                raise Unavailable("email_integrity_conflict")
            return "".join(chunks)
        if not part or type(next_offset) is not int or next_offset != end:
            raise Unavailable("email_integrity_conflict")
        if end > MAX_BODY_JSON_BYTES:
            raise Unavailable("email_body_limit")
        offset = next_offset
    raise Unavailable("email_body_limit")


class View:
    def __init__(self, api, ctx, gateway, source, pending_consent):
        self.api, self.ctx, self.gateway, self.source = api, ctx, gateway, source
        self.pending_consent = pending_consent
        self.now, self.interval = ctx.now, ctx.interval("live")

    def state(self, value, at, reason="email_value_missing"):
        return self.api.state(value, at, self.source, self.interval, self.now, reason)

    def text(self, value, at, revision, limit):
        if not revision:
            return self.state(None, at, "email_masking_required")
        return self.state(masking.text(self.api, value, self.gateway.credential, limit), at)

    def granted_mailboxes(self):
        granted = mailbox_ids(self.gateway.get("mailboxes"))
        # Sorted server-side for consistent labels even if the gateway changes row order.
        for mailbox in sorted(granted):
            key = self.gateway.mailbox_key(mailbox)
            if key not in self.pending_consent:
                yield mailbox, key, granted[mailbox]

    def mailboxes(self):
        result = []
        for index, (_, key, row) in enumerate(self.granted_mailboxes(), 1):
            last_success = source_time(row.get("last_success_at"))
            result.append({
                "key": key,
                "label": self.state(index, self.now),
                "last_success_at": self.state(self.api.iso(last_success), last_success),
                "consecutive_failures": self.state(count(row.get("consecutive_failures")), self.now),
                "last_skipped_count": self.state(count(row.get("last_skipped_count")), last_success or self.now),
            })
        return {"mailboxes": self.state(result, self.now)}

    def archive_scope(self):
        key = self.ctx.params.get("mailbox")
        if not key or not MAILBOX_KEY.fullmatch(key):
            raise self.api.ApiError(400, "invalid_request", "an authorized mailbox key is required")
        for mailbox, granted_key, record in self.granted_mailboxes():
            if hmac.compare_digest(granted_key, key):
                return mailbox, source_time(record.get("last_success_at"))
        raise Unavailable("email_mailbox_not_granted")

    def messages(self):
        mailbox, verified = self.archive_scope()
        after = self.ctx.params.get("after_id", 0)
        limit = self.ctx.params.get("limit", 50)
        data = self.gateway.get("list", mailbox=mailbox, after_id=after, limit=limit, **{"class": "all", "view": "all"})
        revision = mask_revision(data)
        result = []
        at, previous = verified or self.now, after
        entries = rows(data, "items")
        if len(entries) > limit:
            raise Unavailable("email_invalid_response")
        for row in entries:
            ident = count(row.get("id"))
            if ident is None or ident <= previous:
                raise Unavailable("email_invalid_response")
            previous = ident
            result.append({
                "id": str(ident),
                "subject": self.text(row.get("subject"), at, revision, 500),
                "received_at": self.state(self.api.iso(source_time(row.get("received_at"))), at),
            })
        cursor = data.get("next_after_id")
        if "next_after_id" not in data or cursor is not None and (count(cursor) is None or cursor <= after or cursor < previous):
            raise Unavailable("email_invalid_response")
        message_state = self.state(result, at) if result or verified or cursor is not None else self.state(None, None, "email_archive_unverified")
        return {
            "messages": message_state,
            "next_after_id": self.state(str(cursor) if cursor is not None else None, at, "email_end_of_list"),
        }

    def message(self):
        mailbox, verified = self.archive_scope()
        raw = body_text(self.gateway, mailbox, int(self.ctx.args["id"]))
        body = masking.text(self.api, raw, self.gateway.credential)
        if len(json.dumps(body, ensure_ascii=False).encode("utf-8")) > MAX_BODY_JSON_BYTES:
            raise Unavailable("email_body_limit")
        at = verified or self.now
        return {"body": self.state(body, at), "subject": self.state(None, at), "received_at": self.state(None, at)}

    def attachments(self):
        mailbox, verified = self.archive_scope()
        data = self.gateway.get("attachments", mailbox=mailbox, id=int(self.ctx.args["id"]))
        revision, at = mask_revision(data), verified or self.now
        result = [{
            "name": self.text(row.get("filename"), at, revision, 255),
            "size_bytes": self.state(count(row.get("size_bytes")), at),
        } for row in rows(data, "attachments")]
        return {"attachments": self.state(result, at)}

    def drafts(self):
        limit = self.ctx.params.get("limit", 100)
        data = self.gateway.get("drafts", limit=limit)
        entries = rows(data, "items")
        if len(entries) > limit:
            raise Unavailable("email_invalid_response")
        result = []
        for row in entries:
            status = row.get("status")
            if not isinstance(status, str) or not STATUS.fullmatch(status) or self.gateway.credential in status:
                status = None
            result.append({
                "status": self.state(status, self.now),
                "created_at": self.state(self.api.iso(source_time(row.get("created_at"))), self.now),
            })
        return {"drafts": self.state(result, self.now)}


def make_routes(api):
    config = dict(api.config)
    mailbox_settings = config.get("mailbox_settings", {})
    pending_consent = {key for key in config.get("consent_required", [])
                       if mailbox_settings.get(key, {}).get("consent") is not True}

    def handler(operation):
        outbox = operation == "drafts"

        def read(ctx):
            try:
                gateway = Gateway(config, outbox)
                view = View(api, ctx, gateway, OUTBOX if outbox else GATEWAY, pending_consent)
                result = getattr(view, operation)()
            except Unavailable as fault:
                result = unavailable(api, ctx, operation, str(fault))
            if outbox:
                link = config.get("approval_url")
                result["approval_url"] = api.state(link, ctx.now if link else None, CONFIGURATION,
                                                   ctx.interval("live"), ctx.now, "email_approval_link_missing")
            return 200, result, None

        return read

    routes = (
        ("mailboxes", "/mailboxes", "Mailboxes granted to the configured service identity", {}),
        ("messages", "/messages", "A page of archived messages in a granted mailbox",
         {**MAILBOX, **LIMIT, "after_id": ("int:0:%d" % MAX_ID, "archive cursor from the preceding page")}),
        ("message", "/messages/{id}", "Complete verified masked plain-text message body", MAILBOX),
        ("attachments", "/messages/{id}/attachments", "Masked attachment names and recorded sizes", MAILBOX),
        ("drafts", "/drafts", "Draft states and the configured existing approval page", LIMIT),
    )
    return [
        api.Route("email." + name, "/email" + path, handler(name), summary, params,
                  audit=False, etag=False, sensitive=True)
        for name, path, summary, params in routes
    ]
