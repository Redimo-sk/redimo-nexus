#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Write the MCP configuration of the local "nexus" server into a manager's own profile.

Run by the session launcher under the manager's OS account (never as root), before it starts the
official application with:
    --mcp-config <profile>/nexus/mcp.json --strict-mcp-config --allowedTools "mcp__nexus__*"
The file holds no secret and no reference to one: the database login is the manager's OS account
over the local Unix socket, and the session UUID comes from the launcher's environment through
${NEXUS_LEASE_SESSION}. The server serves tools only with the launcher's three expectations
(--expect-thread, --expect-generation, --expect-epoch) and a launch lease; the scoped launcher
appends them to config(). Idempotent: identical content is not rewritten. Atomic: a temporary file
in the same directory replaces the old one. Mode 0600, directory 0700. Prints the path.
"""
import argparse
import json
import os
import sys

TOOL_TIMEOUT_MS = 150000   # per-call limit above the longest next_event wait (100 s)


def config(server, socket, python="/usr/bin/python3"):
    return {"mcpServers": {"nexus": {
        "type": "stdio",
        "command": python,
        "args": ["-I", "-B", server, "--socket", socket],
        "env": {"NEXUS_LEASE_SESSION": "${NEXUS_LEASE_SESSION}"},
        "timeout": TOOL_TIMEOUT_MS,
    }}}


def render(server, socket, python="/usr/bin/python3"):
    return (json.dumps(config(server, socket, python), indent=1, sort_keys=True) + "\n").encode("ascii")


def profile_dir():
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return os.path.abspath(configured) if configured else os.path.join(os.path.expanduser("~"), ".claude")


def write(profile, data):
    """Write <profile>/nexus/mcp.json. Returns (path, changed)."""
    if os.getuid() == 0:
        raise PermissionError("refused_root")
    folder = os.path.join(profile, "nexus")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    for path in (profile, folder):
        info = os.lstat(path)
        if os.path.islink(path) or info.st_uid != os.getuid():
            raise PermissionError("unsafe_profile")
    os.chmod(folder, 0o700)
    target = os.path.join(folder, "mcp.json")
    if os.path.islink(target):
        raise PermissionError("unsafe_profile")
    try:
        with open(target, "rb") as handle:
            if handle.read() == data and (os.stat(target).st_mode & 0o777) == 0o600:
                return target, False
    except FileNotFoundError:
        pass
    temporary = target + ".tmp-%d" % os.getpid()
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    return target, True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", default="/opt/redimo-nexus/current/nexus_mcp.py")
    parser.add_argument("--socket", default="/run/mysqld/mysqld.sock")
    parser.add_argument("--python", default="/usr/bin/python3")
    parser.add_argument("--profile", help="default: $CLAUDE_CONFIG_DIR or ~/.claude")
    args = parser.parse_args(argv)
    for value in (args.server, args.socket, args.python):
        if not os.path.isabs(value):
            parser.error("absolute paths only")
    try:
        path, changed = write(os.path.abspath(args.profile) if args.profile else profile_dir(),
                              render(args.server, args.socket, args.python))
    except PermissionError as err:
        sys.stderr.write(str(err) + "\n")
        return 2
    print(path)
    sys.stderr.write("written\n" if changed else "unchanged\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
