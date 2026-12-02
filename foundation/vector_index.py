# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Local derived index for short project text sections. No source discovery."""
import hashlib
import json
import os
import pwd
import re
import socket
import struct
import uuid
from pathlib import Path
from urllib import request

MODELS = Path("/opt/redimo-nexus-vector/v1")
COLLECTION = "nexus_docs_minilm_e8f8c211_fp32_v1"
BASE = "http://127.0.0.1:6333"
MAX_WIRE = 65536


class LocalEncoder:
    def __init__(self, path):
        from tokenizers import Tokenizer
        import onnxruntime as ort
        ort.disable_telemetry_events()
        self.tokenizer = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(path / "model.onnx"), options, providers=["CPUExecutionProvider"])

    def encode(self, text):
        import numpy as np
        encoding = self.tokenizer.encode(text)
        if len(encoding.ids) > 128:
            raise ValueError("section_too_long")
        feeds = {"input_ids": encoding.ids, "attention_mask": encoding.attention_mask,
                 "token_type_ids": encoding.type_ids}
        inputs = {field.name: np.array([feeds[field.name]], dtype=np.int64)
                  for field in self.model.get_inputs()}
        # No padding, exactly one input sequence, mean pooling as specified upstream.
        hidden = self.model.run(None, inputs)[0][0]
        vector = hidden.mean(axis=0)
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm <= 0 or vector.shape != (384,):
            raise RuntimeError("invalid_model_output")
        return (vector / norm).tolist()


class Index:
    def __init__(self, base=BASE, models=MODELS):
        self.base = base
        self.models = models
        self.encoder = None
        self.http = request.build_opener(request.ProxyHandler({}), NoRedirect())

    def call(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = request.Request(self.base + path, data=data, method=method,
                              headers={"Content-Type": "application/json"})
        with self.http.open(req, timeout=15) as result:
            return json.load(result)["result"]

    def initialize(self):
        path = "/collections/" + COLLECTION
        if not self.call("GET", path + "/exists")["exists"]:
            self.call("PUT", path, {"vectors": {"size": 384, "distance": "Cosine"}})
        config = self.call("GET", path)["config"]["params"]["vectors"]
        if config["size"] != 384 or config["distance"] != "Cosine":
            raise RuntimeError("collection_mismatch")
        self.call("PUT", path + "/index?wait=true",
                  {"field_name": "project", "field_schema": "integer"})

    def handle(self, uid, msg):
        if not isinstance(msg, dict):
            raise ValueError("invalid_request")
        if msg == {"op": "health"}:
            if uid != 0:
                raise PermissionError()
            info = self.call("GET", "/collections/" + COLLECTION)
            return {"collection": COLLECTION, "stored_sections": info["points_count"]}
        try:
            console = pwd.getpwnam("nexus-console").pw_uid
        except KeyError:
            raise PermissionError() from None
        if uid == 0 or uid != console:
            raise PermissionError()
        project, op = msg.get("project"), msg.get("op")
        if type(project) is not int or not 1 <= project <= 2147483647:
            raise ValueError("invalid_project")
        fields = {"put": {"source", "section", "text"}, "remove": {"source", "section"},
                  "search": {"text", "sources"}}
        if op not in fields or set(msg) != fields[op] | {"project", "op"}:
            raise ValueError("invalid_request")
        path = "/collections/" + COLLECTION + "/points"
        if op != "search":
            for key in ("source", "section"):
                if not isinstance(msg[key], str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,120}", msg[key]):
                    raise ValueError("invalid_reference")
            point = str(uuid.uuid5(uuid.NAMESPACE_URL, f"nexus:vector:{project}:{msg['source']}:{msg['section']}"))
        if op == "remove":
            self.call("POST", path + "/delete?wait=true", {"points": [point]})
            return {"removed": True}
        if op == "search":
            sources = msg["sources"]
            if not isinstance(sources, list) or not 1 <= len(sources) <= 128 or any(
                    not isinstance(ref, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", ref) for ref in sources):
                raise ValueError("invalid_reference")
        text = msg["text"]
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 8192:
            raise ValueError("invalid_text")
        if self.encoder is None:
            self.encoder = LocalEncoder(self.models)
        vector = self.encoder.encode(text)
        if op == "put":
            payload = {"project": project, "source": msg["source"], "section": msg["section"],
                       "sha256": hashlib.sha256(text.encode()).hexdigest()}
            self.call("PUT", path + "?wait=true", {"points": [{"id": point, "vector": vector, "payload": payload}]})
            return payload
        result = self.call("POST", path + "/query", {"query": vector, "limit": 5,
                           "filter": {"must": [{"key": "project", "match": {"value": project}},
                                               {"key": "source", "match": {"any": sources}}]},
                           "with_payload": True, "with_vector": False})
        hits = []
        for hit in result["points"]:
            payload = hit["payload"]
            if payload["project"] != project or payload["source"] not in sources:
                raise RuntimeError("scope_mismatch")
            hits.append({key: payload[key] for key in ("source", "section", "sha256")} | {"score": hit["score"]})
        return hits


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def serve(index, listener):
    while True:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(4)
            try:
                _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                with conn.makefile("rb") as stream:
                    line = stream.readline(MAX_WIRE + 1)
                if len(line) > MAX_WIRE or not line.endswith(b"\n"):
                    raise ValueError("invalid_request")
                reply = {"ok": True, "result": index.handle(uid, json.loads(line))}
            except PermissionError:
                reply = {"ok": False, "error": "project_access_denied"}
            except (ValueError, KeyError, TypeError, RecursionError, UnicodeError) as exc:
                allowed = {"invalid_request", "invalid_text", "invalid_reference", "section_too_long", "invalid_project"}
                reply = {"ok": False, "error": str(exc) if str(exc) in allowed else "invalid_request"}
            except Exception:
                reply = {"ok": False, "error": "index_unavailable"}
            try:
                conn.sendall(json.dumps(reply).encode() + b"\n")
            except OSError:
                pass


if __name__ == "__main__":
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise SystemExit("requires local systemd listening socket")
    index = Index()
    index.initialize()
    serve(index, socket.socket(fileno=3))
