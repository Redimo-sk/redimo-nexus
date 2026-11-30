# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the email routes through the core and synthetic loopback gateways."""
import datetime as dt
import http.client
import http.server
from importlib import import_module
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qsl, urlencode, urlsplit

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import nexus_core as core

LOOPBACK = "127.0.0.1"
GATEWAY_PREFIX = "/api/email/v2/"
CORE_PREFIX = "/api/v1/email/"
APPROVAL_URL = "https://approval.example.org/outbox"
REQUIRED_FIELDS = {"value", "source", "measured_at", "freshness"}


class FakeGateway(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        endpoint = url.path.removeprefix(GATEWAY_PREFIX)
        params = dict(parse_qsl(url.query))
        authenticated = self.headers.get("X-Agent-Key") == self.server.key
        self.server.seen.append((endpoint, params, authenticated))
        if authenticated:
            status, payload, headers = self.server.respond(endpoint, params)
        else:
            status, payload, headers = 401, {}, {}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


class EmailTest(unittest.TestCase):
    @classmethod
    def server(cls, handler):
        server = core.Server((LOOPBACK, 0), handler)
        cls.addClassCleanup(server.server_close)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)
        return server

    @staticmethod
    def verify(bearer):
        if bearer != "test-d1":
            raise core.ApiError(403, "forbidden", "the D1 role is required")
        return {"sub": "fixture-reader", "trust": "D1"}

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.key = secrets.token_urlsafe(24)
        cls.key_path = Path(tmp.name) / "prepared-key"
        fd = os.open(cls.key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(cls.key + "\n")
        cls.gateway = cls.server(FakeGateway)
        cls.outbox = cls.server(FakeGateway)
        for server in (cls.gateway, cls.outbox):
            server.key = cls.key
            server.seen = []
        config = {
            "gateway_url": f"http://{LOOPBACK}:{cls.gateway.server_port}",
            "outbox_url": f"http://{LOOPBACK}:{cls.outbox.server_port}",
            "approval_url": APPROVAL_URL,
            "agent": "fixture-reader",
            "key_ref": "fixture-reader-reference",
            "key_file": str(cls.key_path),
        }
        core.load_modules(["email"], {"email": config})
        cls.module = core.MODULE_OBJECTS["email"]
        cls.synthetic = import_module(cls.module.__name__ + ".synthetic")

        cls.audit = Mock()
        app = SimpleNamespace(
            cfg={}, auth=SimpleNamespace(verify=cls.verify), db=object(), legacy="unused",
            register_snapshot=lambda: None, audit=cls.audit, audit_reads=True,
            busy=threading.BoundedSemaphore(4), bucket=core.Bucket(10000), failed=core.FailedAuth(20), page_max=100,
        )
        core.start_modules(app)
        handler = type("EmailCoreHandler", (core.Handler,), {"app": app})
        cls.nexus = cls.server(handler)

    def setUp(self):
        logs = patch.object(core, "log")
        self.log = logs.start()
        self.addCleanup(logs.stop)
        self.audit.reset_mock()
        self.gateway.seen.clear()
        self.outbox.seen.clear()
        self.gateway.respond = self.fixture
        self.outbox.respond = self.fixture

    def tearDown(self):
        self.assertFalse(self.key in repr(self.log.call_args_list), "prepared key appeared in a log entry")

    def fixture(self, endpoint, params):
        return 200, self.synthetic.payload(endpoint, params), {}

    def request(self, endpoint, query=None, *, bearer="test-d1", method="GET"):
        path = CORE_PREFIX + endpoint
        if query:
            path += "?" + urlencode(query)
        conn = http.client.HTTPConnection(LOOPBACK, self.nexus.server_port, timeout=5)
        try:
            headers = {"Authorization": "Bearer " + bearer} if bearer else {}
            conn.request(method, path, headers=headers)
            resp = conn.getresponse()
            payload = resp.read().decode("utf-8")
            self.assertFalse(self.key in payload, "prepared key appeared in the API response")
            self.assertEqual(resp.getheader("Cache-Control"), "no-store")
            self.assertIsNone(resp.getheader("ETag"))
            return resp.status, json.loads(payload)
        finally:
            conn.close()

    def data(self, endpoint, query=None):
        status, body = self.request(endpoint, query)
        self.assertEqual(status, 200, body)
        self.assertIn("meta", body)
        document = body["data"]
        operation = endpoint
        if endpoint.startswith("messages/"):
            operation = "attachments" if endpoint.endswith("/attachments") else "message"
        self.assertEqual(set(document), set(self.module.shapes.DOCUMENTS[operation]))
        return document

    def value(self, datum, source="email.gateway"):
        self.assertTrue(REQUIRED_FIELDS <= set(datum), datum)
        self.assertEqual(datum["source"], source)
        if datum["value"] is not None:
            self.assertIsNotNone(datum["measured_at"])
        else:
            self.assertTrue(datum.get("reason"), datum)
        return datum["value"]

    def reason(self, datum, expected, source="email.gateway"):
        self.assertIsNone(self.value(datum, source))
        self.assertEqual(datum["reason"], expected)

    def mailbox_key(self):
        mailboxes = self.value(self.data("mailboxes")["mailboxes"])
        self.assertTrue(mailboxes)
        return mailboxes[0]["key"]

    def test_mailbox_uses_source_timestamp_and_distinguishes_missing_from_zero(self):
        mailboxes = self.value(self.data("mailboxes")["mailboxes"])
        mailbox = mailboxes[0]
        last_success = mailbox["last_success_at"]
        expected = core.iso(dt.datetime.fromisoformat(self.synthetic.STAMP))
        self.assertEqual(self.value(last_success), expected)
        self.assertEqual(last_success["measured_at"], expected)
        self.assertEqual(last_success["freshness"], "unverified_24h")
        self.assertEqual(self.value(mailbox["consecutive_failures"]), 0)
        self.reason(mailbox["last_skipped_count"], "email_value_missing")

    def test_routes_are_get_only_with_d1_and_no_database_audit(self):
        routes = {route.name: route for route in core.ROUTES if route.name.startswith("email.")}
        self.assertEqual(set(routes), {"email.mailboxes", "email.messages", "email.message", "email.attachments", "email.drafts"})
        self.assertTrue(all(route.auth == "d1" and not route.audit and not route.etag for route in routes.values()))
        self.assertIn("email", core.openapi()["info"]["x-nexus-modules"])
        openapi_paths = set()
        for path, methods in core.openapi()["paths"].items():
            if path.startswith("/email/"):
                self.assertEqual(set(methods) - {"parameters"}, {"get"})
                self.assertEqual(methods["get"]["security"], [{"bearer": []}])
                openapi_paths.add(path)
        self.assertEqual(openapi_paths, {route.template for route in routes.values()})
        self.assertEqual(self.request("mailboxes", bearer=None)[0], 401)
        self.assertEqual(self.request("mailboxes", bearer="test-no-role")[0], 403)
        self.assertEqual(self.request("mailboxes", method="POST")[0], 405)
        self.assertEqual(self.gateway.seen, [])
        self.audit.reset_mock()  # the core may audit its own rejected authorization
        self.mailbox_key()
        self.audit.write.assert_not_called()

    def test_saved_openapi_keeps_route_definitions(self):
        spec = json.loads((CORE / "openapi-email.json").read_text(encoding="utf-8"))
        spec.pop("x-license")
        spec.pop("x-email-contract")
        self.assertEqual(spec, core.openapi())

    def test_example_configuration_and_unsafe_values(self):
        example = CORE.parent / "deploy/templates/email.example.json"
        settings = json.loads(example.read_text(encoding="utf-8"))["module_config"]["email"]
        self.assertEqual(self.module.validate_config(settings), [])
        for cfg in (
            {"gateway_url": "file:///fixture"},
            {"gateway_url": "http://gateway.example.org/api/email/v2"},
            {"gateway_url": "http://gateway.example.org?unexpected=1"},
            {"approval_url": "javascript:fixture"},
            {"approval_url": "http://approval.example.org/outbox"},
            {"key_file": "relative"},
            {"timeout_s": True},
            {"unknown": "fixture"},
        ):
            with self.subTest(cfg=cfg):
                self.assertTrue(self.module.validate_config(settings | cfg))

    def test_live_granted_mailboxes_and_paged_message_list(self):
        key = self.mailbox_key()
        self.assertNotEqual(key, self.synthetic.MAILBOX)
        self.assertNotIn(self.synthetic.MAILBOX, json.dumps(self.data("mailboxes")))
        result = self.data("messages", {"mailbox": key, "after_id": 0, "limit": 1})
        messages = self.value(result["messages"])
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["id"], str(self.synthetic.MESSAGE_ID))
        self.assertIsInstance(self.value(messages[0]["subject"]), str)
        self.assertIsInstance(self.value(messages[0]["received_at"]), str)
        next_after_id = self.value(result["next_after_id"])
        self.assertEqual(next_after_id, messages[0]["id"])
        next_data = self.data("messages", {"mailbox": key, "after_id": next_after_id, "limit": 1})
        self.assertNotEqual(self.value(next_data["messages"])[0]["id"], next_after_id)
        self.reason(next_data["next_after_id"], "email_end_of_list")
        endpoint, params, authenticated = self.gateway.seen[-1]
        self.assertEqual((endpoint, authenticated), ("list", True))
        self.assertEqual(params["mailbox"], self.synthetic.MAILBOX)
        self.assertEqual((params["after_id"], params["limit"]), (next_after_id, "1"))

        def revoked(endpoint, params):
            status, payload, headers = self.fixture(endpoint, params)
            if endpoint == "mailboxes":
                payload["mailboxes"] = []
            return status, payload, headers

        self.gateway.respond = revoked
        self.gateway.seen.clear()
        result = self.data("messages", {"mailbox": key})
        self.reason(result["messages"], "email_mailbox_not_granted")
        self.assertEqual(self.gateway.seen, [("mailboxes", {}, True)])

    def test_gateway_access_and_integrity_statuses_are_not_retried(self):
        for status in (401, 403, 409, 410, 421, 423):
            with self.subTest(status=status):
                self.gateway.seen.clear()
                self.gateway.respond = lambda _endpoint, _params: (status, {"detail": "Inert upstream detail"}, {})
                result = self.data("mailboxes")
                self.reason(result["mailboxes"], "email_gateway_%d" % status)
                self.assertNotIn("Inert upstream detail", json.dumps(result))
                self.assertEqual(self.gateway.seen, [("mailboxes", {}, True)])

    def test_redirect_is_not_followed_with_agent_header(self):
        location = f"http://{LOOPBACK}:{self.outbox.server_port}{GATEWAY_PREFIX}mailboxes"
        self.gateway.respond = lambda _endpoint, _params: (302, {}, {"Location": location})
        mailbox_state = self.data("mailboxes")["mailboxes"]
        self.assertIsNone(self.value(mailbox_state))
        self.assertEqual(self.gateway.seen, [("mailboxes", {}, True)])
        self.assertEqual(self.outbox.seen, [])

    def test_group_or_other_readable_key_is_refused(self):
        self.key_path.chmod(0o640)
        self.addCleanup(self.key_path.chmod, 0o600)
        self.reason(self.data("mailboxes")["mailboxes"], "email_credential_unavailable")
        self.assertEqual(self.gateway.seen, [])

    def test_mismatched_identity_does_not_expose_mailboxes(self):
        def other_identity(endpoint, params):
            status, payload, headers = self.fixture(endpoint, params)
            payload["agent"] = "unrecognized-fixture"
            return status, payload, headers

        self.gateway.respond = other_identity
        self.reason(self.data("mailboxes")["mailboxes"], "email_identity_mismatch")
        self.assertEqual(self.gateway.seen, [("mailboxes", {}, True)])

    def test_body_is_complete_only_after_verified_pages(self):
        first = "Prvá syntetická strana.\n"
        second = "Second synthetic page."
        key = self.mailbox_key()
        route = f"messages/{self.synthetic.MESSAGE_ID}"

        def paginate(endpoint, params):
            status, payload, headers = self.fixture(endpoint, params)
            if endpoint == "body":
                payload["total_characters"] = len(first) + len(second)
                if params["offset"] == "0":
                    payload.update(body_text=first, next_offset=len(first), complete=False)
                else:
                    payload.update(body_text=second, next_offset=None, complete=True)
            return status, payload, headers

        self.gateway.respond = paginate
        result = self.data(route, {"mailbox": key})
        self.assertEqual(self.value(result["body"]), first + second)
        self.assertIsNone(self.value(result["subject"]))
        self.assertIsNone(self.value(result["received_at"]))
        pages = [params for endpoint, params, authenticated in self.gateway.seen if endpoint == "body" and authenticated]
        self.assertEqual([params["offset"] for params in pages], ["0", str(len(first))])
        probe = self.synthetic.payload("body", {"mailbox": self.synthetic.MAILBOX, "id": self.synthetic.MESSAGE_ID, "offset": 0})
        self.assertEqual(pages[1]["view_revision"], probe["masking"]["view_revision"])

        mutations = (
            ("view_revision", "0" * 16), ("archive_raw_sha256", "0" * 64), ("applied", False),
            ("total_characters", len(first) + len(second) + 1),
        )
        for field, bad in mutations:
            with self.subTest(field=field):
                def inconsistent_page(endpoint, params):
                    status, payload, headers = paginate(endpoint, params)
                    if endpoint == "body":
                        if field == "total_characters" and params["offset"] == "0":
                            payload[field] = bad
                        elif field != "total_characters" and params["offset"] != "0":
                            target = payload if field == "archive_raw_sha256" else payload["masking"]
                            target[field] = bad
                    return status, payload, headers

                self.gateway.respond = inconsistent_page
                self.gateway.seen.clear()
                result = self.data(route, {"mailbox": key})
                expected = "email_masking_required" if field == "applied" else "email_integrity_conflict"
                self.reason(result["body"], expected)
                self.assertNotIn(first.rstrip(), json.dumps(result))
                self.assertNotIn(second, json.dumps(result))
                self.assertEqual([call[0] for call in self.gateway.seen].count("body"), 2)

    def test_body_masks_contacts_links_and_a_reflected_key(self):
        contact = "specimen@example.org"
        link = "https://content.example.org/fixture"

        def private_text(endpoint, params):
            status, payload, headers = self.fixture(endpoint, params)
            if endpoint == "body":
                body = f"Synthetic text containing {contact}, {link} and {self.key}."
                payload.update(body_text=body, total_characters=len(body), next_offset=None, complete=True)
            return status, payload, headers

        self.gateway.respond = private_text
        result = self.data(f"messages/{self.synthetic.MESSAGE_ID}", {"mailbox": self.mailbox_key()})
        text = self.value(result["body"])
        self.assertIn("Synthetic text containing", text)
        self.assertNotIn(contact, text)
        self.assertNotIn(link, text)

    def test_unverified_masking_withholds_subjects_and_attachment_names(self):
        def without_masking(endpoint, params):
            status, payload, headers = self.fixture(endpoint, params)
            if endpoint in {"list", "attachments"}:
                payload.pop("masking", None)
            return status, payload, headers

        self.gateway.respond = without_masking
        query = {"mailbox": self.mailbox_key()}
        result = self.data("messages", query)
        messages = self.value(result["messages"])
        self.assertTrue(messages)
        self.reason(messages[0]["subject"], "email_masking_required")
        self.assertIsInstance(self.value(messages[0]["received_at"]), str)

        result = self.data(f"messages/{self.synthetic.MESSAGE_ID}/attachments", query)
        attachments = self.value(result["attachments"])
        self.assertTrue(attachments)
        self.reason(attachments[0]["name"], "email_masking_required")
        self.assertIsInstance(self.value(attachments[0]["size_bytes"]), int)

    def test_attachment_metadata_only_and_draft_read_outbox(self):
        key = self.mailbox_key()
        route = f"messages/{self.synthetic.MESSAGE_ID}/attachments"
        result = self.data(route, {"mailbox": key})
        attachments = self.value(result["attachments"])
        self.assertTrue(attachments)
        for attachment in attachments:
            self.assertEqual(set(attachment), {"name", "size_bytes"})
            self.assertIsInstance(self.value(attachment["name"]), str)
            self.assertIsInstance(self.value(attachment["size_bytes"]), int)
        self.assertEqual(self.gateway.seen[-1][0], "attachments")
        self.assertNotIn("attachment", [call[0] for call in self.gateway.seen])

        result = self.data("drafts", {"limit": 3})
        self.assertEqual(self.value(result["approval_url"], "email.configuration"), APPROVAL_URL)
        drafts = self.value(result["drafts"], "email.outbox")
        self.assertTrue(drafts)
        for draft in drafts:
            self.assertEqual(set(draft), {"status", "created_at"})
            self.assertIsInstance(self.value(draft["status"], "email.outbox"), str)
            self.assertIsInstance(self.value(draft["created_at"], "email.outbox"), str)
        self.assertEqual(self.outbox.seen, [("drafts", {"limit": "3"}, True)])
        self.assertNotIn("drafts", [call[0] for call in self.gateway.seen])


if __name__ == "__main__":
    unittest.main()
