# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only v2 transport with an identity and origin fixed by service configuration."""
import hashlib
import hmac
import http.client
import json
import os
import re
import stat
import time
import urllib.error
import urllib.parse
import urllib.request

from .waiting import Unavailable


ARCV2 = "/api/email/v2/"
ARCHIVE_ENDPOINTS = {"mailboxes", "list", "body", "attachments"}
STOP_STATUSES = {401, 403, 404, 409, 410, 413, 421, 423, 429}
KEY_MAX = 4096
KEY_FORMAT = re.compile(rb"[!-~]{1,%d}" % KEY_MAX)
RESPONSE_MAX = 4 * 1024 * 1024


def read_credential(path):
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid()):
            raise Unavailable("email_credential_unavailable")
        with os.fdopen(fd, "rb") as stream:
            fd = None
            raw = stream.read(KEY_MAX + 3)
        value = raw.removesuffix(b"\n").removesuffix(b"\r")
        if not KEY_FORMAT.fullmatch(value):
            raise Unavailable("email_credential_unavailable")
        return value.decode("ascii")
    except OSError:
        raise Unavailable("email_credential_unavailable") from None
    finally:
        if fd is not None:
            os.close(fd)


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Gateway:
    def __init__(self, config, outbox=False):
        if not config:
            raise Unavailable("email_not_configured")
        origin = config.get("outbox_url" if outbox else "gateway_url")
        if not origin:
            raise Unavailable("email_outbox_not_configured")
        self.origin = origin.rstrip("/")
        self.agent = config["agent"]
        self.outbox = outbox
        self.credential = read_credential(config["key_file"])
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.deadline = time.monotonic() + config.get("timeout_s", 5)

    def mailbox_key(self, mailbox):
        # An address is never sent to the browser, including as a reversible URL parameter.
        data = b"email-mailbox\0" + mailbox.encode("utf-8")
        return hmac.new(self.credential.encode("ascii"), data, hashlib.sha256).hexdigest()

    def get(self, endpoint, **params):
        allowed = {"drafts"} if self.outbox else ARCHIVE_ENDPOINTS
        if endpoint not in allowed:
            raise ValueError("unsupported email operation")
        url = self.origin + ARCV2 + endpoint
        if params:
            url += "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(url, method="GET", headers={
            "Accept": "application/json",
            "X-Agent-Key": self.credential,
        })
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Unavailable("email_gateway_unavailable")
        try:
            with self.opener.open(request, timeout=remaining) as response:
                if response.status != 200 or response.geturl() != url:
                    raise Unavailable("email_invalid_response")
                raw = response.read(RESPONSE_MAX + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            reason = "email_gateway_" + str(status) if status in STOP_STATUSES else "email_gateway_unavailable"
            raise Unavailable(reason) from None
        except (OSError, http.client.HTTPException):
            raise Unavailable("email_gateway_unavailable") from None
        if len(raw) > RESPONSE_MAX:
            raise Unavailable("email_invalid_response")
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        except (ValueError, RecursionError):
            raise Unavailable("email_invalid_response") from None
        if not isinstance(data, dict):
            raise Unavailable("email_invalid_response")
        if data.get("agent") != self.agent:
            raise Unavailable("email_identity_mismatch")
        if not self.outbox:
            boundary = data.get("trust_boundary")
            if not isinstance(boundary, dict) or boundary.get("action_authority") != "none":
                raise Unavailable("email_invalid_response")
        if "mailbox" in params and data.get("mailbox") != params["mailbox"]:
            raise Unavailable("email_integrity_conflict")
        if "id" in params and (type(data.get("id")) is not int or data["id"] != params["id"]):
            raise Unavailable("email_integrity_conflict")
        return data
