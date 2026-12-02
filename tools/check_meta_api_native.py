# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Verify the official binary against an isolated synthetic, loopback-only model."""
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import meta_api_native as muse


class Fixture(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        assert self.path == "/muse-code/models"
        out = json.dumps({"data": [{"id": "muse-spark-1.3", "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        assert self.path == "/v1/responses"
        assert self.headers["Authorization"] == "Bearer LLM|local-nonworking-test-credential"
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert data["model"] == "muse-spark-1.3" and not data.get("tools")
        self.seen.append(data["model"])
        message = {"type": "message", "id": "msg_fixture", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": "OK", "annotations": []}]}
        response = {"id": "resp_fixture", "object": "response", "model": data["model"],
                    "status": "completed", "output": [message],
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
        events = [
            ("response.created", {"response": dict(response, output=[], status="in_progress")}),
            ("response.output_item.added", {"output_index": 0, "item": dict(message, content=[], status="in_progress")}),
            ("response.output_text.delta", {"output_index": 0, "content_index": 0, "item_id": message["id"], "delta": "OK"}),
            ("response.output_text.done", {"output_index": 0, "content_index": 0, "item_id": message["id"], "text": "OK"}),
            ("response.output_item.done", {"output_index": 0, "item": message}),
            ("response.completed", {"response": response}),
        ]
        stream = "".join(f"event: {event}\ndata: {json.dumps(dict(fields, type=event, sequence_number=i))}\n\n"
                         for i, (event, fields) in enumerate(events)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(stream)))
        self.end_headers()
        self.wfile.write(stream)


def main(binary):
    with binary.open("rb") as source:
        assert hashlib.file_digest(source, "sha256").hexdigest() == muse.meta_native.SHA256
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server, tempfile.TemporaryDirectory(dir="/dev/shm") as memory:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        endpoint = f"http://127.0.0.1:{server.server_port}/v1"
        with patch.object(muse, "available", return_value=True), patch.object(muse.meta_native, "BINARY", binary), \
                patch.object(muse, "RUNTIME", Path(memory)), patch.object(muse, "API", endpoint), \
                patch.dict(os.environ, {"META_API_KEY": "invalid-inherited-key", "MUSE_TRANSPORT_TRACE": "1"}):
            key = "LLM|local-nonworking-test-credential"
            for value in (False, None, "true", 1):
                try:
                    muse.finish(key, "muse-spark-1.3", api_consent=value)
                except muse.ProviderError:
                    pass
                else:
                    raise AssertionError("Unconfirmed billing was accepted")
            assert not Fixture.seen
            try:
                muse.finish(key, "muse-spark-1.3-contributor", api_consent=True)
            except muse.ProviderError:
                pass
            else:
                raise AssertionError("Contributor model accepted")
            muse.finish(key, "muse-spark-1.3", api_consent=True)
            assert muse.ready() and muse.plan("Synthetic local plan") == "OK"
            muse.disconnect()
            assert not muse.ready() and len(Fixture.seen) == 2 and not list(Path(memory).iterdir())
        server.shutdown()
    print("Verified pinned Muse Code, billing consent, native authentication, two tool-free calls and disconnect.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
