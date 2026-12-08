# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated root fixture. Arguments are exact old/new helper files from Git or verified slots."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import nexus_upgrade as g
import stage_codex_pty_helper as k


def check(old, new):
    with tempfile.TemporaryDirectory(prefix="nexus-pty-stage.", dir="/run") as tmp:
        base = Path(tmp)
        base.chmod(0o755)
        dest = base / k.NAME
        changes = []
        active = ""
        def systemctl(*args):
            assert args[0] in ("show", "list-units")
            return 0, "inactive" if args[0] == "show" else active
        node = SimpleNamespace(base=base, systemctl=systemctl)
        revs = []
        pins = tuple(g.digest(path.read_bytes()) for path in (old,new))
        assert pins in k.APPROVED_PAIRS
        for source, pin in zip((old,new),pins):
            data = source.read_bytes()
            assert g.digest(data) == pin
            sums = f"{pin}  {k.NAME}\n".encode()
            revs.append(g.digest(sums))
            slot = base / "releases" / revs[-1]
            slot.mkdir(parents=True)
            g.atomic(slot / k.NAME, data)
            g.atomic(slot / "SHA256SUMS", sums)
        user = base / "synthetic"
        user.mkdir(mode=0o700)
        os.chown(user, 65534, 65534)
        def tmux(*args):
            return subprocess.check_output(["runuser", "-u", "nobody", "--", "env", "SHELL=/bin/bash", "/usr/bin/tmux",
                                           "-S", str(user / "sock"), *args], text=True).strip()
        def identity():
            pid = int(tmux("display-message", "-t", "test:0.0", "-p", "#{pane_pid}"))
            return pid, Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
        tmux("new-session", "-d", "-s", "test", "/bin/sleep", "120")
        try:
            original = identity()
            with patch.object(k, "INSTALLED", dest):
                g.atomic(dest, b"unrecognized")
                try: k.stage(g, node, *revs)
                except g.Refused: pass
                else: raise AssertionError("unknown helper accepted")
                assert dest.read_bytes() == b"unrecognized"
                g.atomic(dest, old.read_bytes())
                active = "redimo-nexus-pty-control@test.service"  # check-public: allow email (synthetic systemd instance for the active-controller test)
                try: k.stage(g,node,*revs)
                except g.Refused: pass
                else: raise AssertionError("active controller accepted")
                assert dest.read_bytes() == old.read_bytes()
                active = ""
                for rollback in (False, False, True, True):
                    inode = dest.stat().st_ino
                    k.stage(g, node, *revs, rollback=rollback)
                    changes.append(dest.stat().st_ino != inode)
                    assert dest.read_bytes() == (old if rollback else new).read_bytes()
                    assert identity() == original
                assert changes == [True, False, True, False]
            print("PASS exact helper apply/replay/rollback/replay, unchanged tmux task PID/start; unknown bytes and active controller refused.")
        finally:
            tmux("kill-server")


if __name__ == "__main__":
    check(*map(Path,sys.argv[1:]))
