# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Send one local request from stdin without logging input or consulting a provider."""
import json
import socket
import sys


def send(path, payload):
    wire = json.dumps(payload, ensure_ascii=False).encode() + b"\n"
    if len(wire) > 65536:
        raise ValueError("request_too_large")
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(45)
        conn.connect(path)
        conn.sendall(wire)
        with conn.makefile("rb") as stream:
            return json.loads(stream.readline(65537))


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise ValueError()
        result = send("/run/redimo-nexus-vector.sock", json.loads(raw))
        print(json.dumps(result, ensure_ascii=False))
        sys.exit(0 if result.get("ok") else 1)
    except (OSError, ValueError, RecursionError):
        sys.exit("invalid_request_or_unavailable")
