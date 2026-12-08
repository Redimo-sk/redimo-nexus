# SPDX-License-Identifier: AGPL-3.0-only
"""Client for the installation's project-bound GitHub service. No credential enters the portal."""
import json
import re
import socket

SOCKET = "/run/redimo-nexus-github.sock"
MAX_REPLY = 23 * 1024 * 1024


def operation(project_id, repository, action, arguments):
    request = json.dumps({"project": project_id, "repository": repository, "action": action,
                          "arguments": arguments}, ensure_ascii=True).encode("ascii") + b"\n"
    if len(request) > 32768:
        raise ValueError("github_request_too_large")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(100)
            try:
                peer.connect(SOCKET)
            except FileNotFoundError:
                return None
            peer.sendall(request)
            peer.shutdown(socket.SHUT_WR)
            with peer.makefile("rb") as stream:
                line = stream.readline(MAX_REPLY + 1)
            if len(line) > MAX_REPLY or not line.endswith(b"\n"):
                raise ValueError("invalid reply")
            answer = json.loads(line)
    except (OSError, ValueError, RecursionError, AttributeError) as exc:
        raise ValueError("github_broker_unavailable") from exc
    if isinstance(answer, dict):
        result = answer.get("result")
        if answer.get("ok") is True and "result" in answer and (result is None or isinstance(result, dict)):
            return result
        code = answer.get("error")
        if answer.get("ok") is False and isinstance(code,str) and re.fullmatch("github_[a-z_]{1,60}", code):
            raise ValueError(code)
    raise ValueError("github_broker_unavailable")
