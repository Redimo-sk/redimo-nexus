# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Fields published by the email API. Navigation keys and IDs are never display values."""

GATEWAY = "email.gateway"
OUTBOX = "email.outbox"
CONFIGURATION = "email.configuration"

DOCUMENTS = {
    "mailboxes": ("mailboxes",),
    "messages": ("messages", "next_after_id"),
    "message": ("body", "subject", "received_at"),
    "attachments": ("attachments",),
    "drafts": ("drafts", "approval_url"),
}

# These are the published v2 JSON fields, not names from an installation database.
ROWS = {
    "mailboxes": ("key", "label", "last_success_at", "consecutive_failures", "last_skipped_count"),
    "messages": ("id", "subject", "received_at"),
    "attachments": ("name", "size_bytes"),
    "drafts": ("status", "created_at"),
}
