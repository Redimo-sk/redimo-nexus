#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""One run of a B1 bot "Grok v Nexuse" under the Grok holder's uid. Started only by grok_nexus_spustac.py.

stdin, first line: {identita, conversation, profil: {version, sha256, role, instructions}, len_priame, model}.
A measuring run instead gets {meranie: true, conversation, model}, writes one line {"meranie": {used_pct, resets_at}}
(grok_nexus_model.meraj) and ends; it uses no tool.
Then strictly one request, one answer: the bot writes {"nastroj": name, "args": {...}} on stdout and reads one answer
line on stdin. It ends with {"koniec": {"odpovede": n, "kod": code}}.

The bot holds no grant, token or address: the launcher adds this bot's grant to each call, so the bot can name a tool
but never another connection. It makes itself non-dumpable at once (no ptrace or /proc access to its memory from
another process of the same uid). The model gets the profile and one message; only this code reads the inbox
(hub_inbox), answers (hub_reply with an idempotency key per message, which also acknowledges) and acknowledges
(hub_ack). The same message is never answered twice: a repeated reply with the same key returns the stored one.
"""
import ctypes
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grok_nexus_model as model  # noqa: E402

TAG = "nexus"
MAX_MESSAGES = 20
LINE_LIMIT = 256 * 1024
PR_SET_DUMPABLE = 4


class ToolError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def nondumpable():
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl")


def unix_sockets_closed():
    """The launcher's filter is in force: a new AF_UNIX socket is refused (EACCES)."""
    import socket
    try:
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close()
    except PermissionError:
        return True
    return False


class Launcher:
    """The pipe to the launcher (stdin/stdout of this process)."""

    def __init__(self, source=None, sink=None):
        self.source = source or sys.stdin.buffer
        self.sink = sink or sys.stdout.buffer

    def line(self):
        raw = self.source.readline(LINE_LIMIT + 1)
        if not raw.endswith(b"\n") or len(raw) > LINE_LIMIT:
            raise EOFError()
        return json.loads(raw)

    def write(self, value):
        self.sink.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
        self.sink.flush()

    def call(self, nazov, /, **args):
        self.write({"nastroj": nazov, "args": args})
        answer = self.line()
        if not isinstance(answer, dict) or answer.get("ok") is not True:
            raise ToolError(str((answer or {}).get("chyba") or "nastroj"))
        return answer.get("vysledok")


def profile_ok(profil):
    role, text = profil.get("role"), profil.get("instructions")
    return (isinstance(role, str) and isinstance(text, str) and isinstance(profil.get("version"), int)
            and hashlib.sha256((role + "\n" + text).encode("utf-8")).hexdigest() == profil.get("sha256"))


def prompt(profil, message):
    parts = ["Si bot „Grok v Nexuse“. Rola: " + profil["role"].strip() + "."]
    if profil["instructions"].strip():
        parts.append("Pokyny vlastníka:\n" + profil["instructions"].strip())
    parts.append("Správa od " + str(message.get("od") or "-") + ":\n" + message["text"])
    parts.append("Odpovedz na túto správu podľa role a pokynov. Napíš len text odpovede.")
    return "\n\n".join(parts)


def serve(link):
    setup = link.line()
    if isinstance(setup, dict) and setup.get("meranie") is True:
        try:
            link.write({"meranie": model.meraj(setup)})
        except model.Failure as failure:
            return 0, failure.code
        return 0, "ok"
    profil = setup.get("profil") if isinstance(setup, dict) else None
    if not isinstance(profil, dict) or not profile_ok(profil):
        return 0, "profil_neplatny"
    link.call("bot_register", tag=TAG, name="Grok v Nexuse", dispatcher=True)
    inbox = link.call("hub_inbox", limit=MAX_MESSAGES, len_priame=True)
    answered = 0
    for message in inbox.get("spravy") or []:
        mid = message.get("id")
        if not isinstance(mid, str) or not isinstance(message.get("text"), str):
            continue
        if setup.get("len_priame") is True and message.get("od") != "ceo":
            continue   # from 80 % of the subscription only the owner's direct messages wake a bot
        if not message["text"].strip():
            link.call("hub_ack", bot=TAG, message_id=mid)
            continue
        try:
            answer = model.odpovedz(setup, prompt(profil, message))
        except model.Failure as failure:
            # Not acknowledged: the message stays at the head of the queue for the next run.
            return answered, failure.code
        try:
            result = link.call("hub_reply", bot=TAG, message_id=mid, text=answer, idempotency_key="b1-" + mid)
        except ToolError as problem:
            if problem.code != "konflikt_idempotencie":
                return answered, problem.code
            # This message already has this bot's answer (an earlier run): acknowledge it, never answer twice.
            link.call("hub_ack", bot=TAG, message_id=mid)
            continue
        if not isinstance(result, dict) or result.get("ack_povodnej") is not True:
            link.call("hub_ack", bot=TAG, message_id=mid)
        answered += 1
    return answered, "ok"


def main():
    if os.getuid() == 0 or os.getuid() != os.geteuid():
        print("grok_nexus_bot_identity", file=sys.stderr)
        return 75
    nondumpable()
    link = Launcher()
    if not unix_sockets_closed():
        # started without grok_nexus_seccomp.py: never run with access to the holder's unix sockets (doplnok 2)
        print("grok_nexus_bot_unix_socket", file=sys.stderr)
        return 75
    try:
        answered, code = serve(link)
    except ToolError as problem:
        answered, code = 0, problem.code
    except (EOFError, ValueError, KeyError, TypeError, AttributeError):
        answered, code = 0, "protokol"
    try:
        link.write({"koniec": {"odpovede": answered, "kod": code}})
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
