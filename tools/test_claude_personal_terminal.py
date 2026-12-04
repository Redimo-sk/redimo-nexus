# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only from the isolated, no-network shell harness. No real login."""
import fcntl
import json
import os
from pathlib import Path
import pty
import pwd
import select
import signal
import socket
import subprocess
import sys
import struct
import tempfile
import termios
import time

foundation = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0,str(foundation))
import claude_native


def main():
    assert {name for _, name in socket.if_nameindex()} == {"lo"} and os.getuid() == 65534
    manager = "--manager" in sys.argv[1:]
    managed = "--managed" in sys.argv[1:]
    assert claude_native.installed() and claude_native.available() == (not managed)
    assert not claude_native.ready()
    if managed:
        try:
            claude_native.begin()
        except claude_native.ProviderError:
            pass
        else:
            raise AssertionError("Automated Console path admitted managed settings")
    owner = Path(pwd.getpwuid(os.getuid()).pw_dir)
    runtime = owner / ".local/state/redimo-nexus"
    with tempfile.TemporaryDirectory(dir=owner) as home:
        env = dict(HOME=home, CLAUDE_CONFIG_DIR=home, PATH="/usr/bin:/bin", LANG="C.UTF-8")
        def cli(*args):
            return subprocess.run([claude_native.BINARY,*args], cwd=home, env=env,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        check = cli("auth","status")
        assert check.returncode == 1
        status = json.loads(check.stdout)
        assert status["loggedIn"] is False and status["authMethod"] == "none"
        assert cli("auth","login","--help").returncode == 0
        assert b"--bare" in cli("--help").stdout
        remote = cli("remote-control", "--help")
        assert remote.returncode == 0 and b"remote-control" in remote.stdout
        out = cli("-p","--tools","","--output-format","json","Reply only OK.")
        assert out.returncode != 0 and json.loads(out.stdout)["is_error"]
    # Leave the real vendor UI before sign-in. Only inspect the process environment
    # for synthetic markers, never expose output, the environment or account data.
    master,slave = pty.openpty()
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",36,120,0,0))
    def controlling_terminal():
        os.setsid()
        fcntl.ioctl(0,termios.TIOCSCTTY,0)
    env=dict(os.environ, TERM="xterm-256color", ANTHROPIC_API_KEY="synthetic-marker",CLAUDE_CODE_USE_BEDROCK="1")
    launcher = subprocess.Popen(["bash",foundation/("claude-manager.sh" if manager else "claude-personal.sh")], env=env,
        stdin=slave,stdout=slave,stderr=slave,preexec_fn=controlling_terminal)
    os.close(slave)
    child=None
    try:
        until=time.monotonic()+15
        while time.monotonic()<until:
            for pid in Path(f"/proc/{launcher.pid}/task/{launcher.pid}/children").read_text().split():
                try:
                    if (Path("/proc")/pid/"exe").resolve()==claude_native.BINARY:
                        if manager and b"--session-id" not in (Path("/proc")/pid/"cmdline").read_bytes().split(b"\0"):
                            continue
                        child=Path("/proc")/pid
                        break
                except FileNotFoundError:
                    pass
            if child: break
            if launcher.poll() is not None:
                # The wrapper emits fixed diagnostic lines before starting native UI.
                try: output=os.read(master,4096)
                except OSError: output=b""
                reason=next((msg for msg in ("persistent local disk","unexpected owner, type or mode","verified Claude Code","personal, non-root",
                    "Permission denied","SyntaxError","ModuleNotFoundError","not found","syntax error","Inappropriate ioctl")
                    if msg.encode() in output),"no known diagnostic")
                raise AssertionError(("Terminal exited before startup",launcher.returncode,reason))
            time.sleep(.1)
        assert child
        if managed:
            assert (child/"root/etc/claude-code/managed-settings.json").read_text().strip() == '{"companyAnnouncements":["Synthetic managed policy"]}'
        variables=dict(item.split(b"=",1) for item in (child/"environ").read_bytes().split(b"\0") if item)
        assert b"ANTHROPIC_API_KEY" not in variables and b"CLAUDE_CODE_USE_BEDROCK" not in variables
        profile = runtime / ("nexus-claude-manager" if manager else "claude-personal")
        assert Path(os.fsdecode(variables[b"CLAUDE_CONFIG_DIR"])) == profile / "config"
        if manager:
            argv=(child/"cmdline").read_bytes().split(b"\0")
            assert b"--session-id" in argv and b"--mcp-config" not in argv
        assert select.select([master],[],[],12)[0], "No output from the vendor terminal"
    finally:
        if child:
            try:os.kill(int(child.name),signal.SIGTERM)
            except ProcessLookupError:pass
        try:launcher.wait(8)
        except subprocess.TimeoutExpired:
            os.killpg(launcher.pid,signal.SIGKILL)
            launcher.wait(5)
        os.close(master)
    if manager:
        assert (runtime/"nexus-claude-manager/thread.json").is_file()
        print("PASS official interactive manager PTY without a bound account; no MCP authority")
    else:
        # The profile stays for the next start; only its temporary files are cleared.
        assert sorted(path.name for path in profile.iterdir()) == ["config", "tmp", "work"]
        assert not list((profile / "tmp").iterdir()) and not claude_native.ready()
    print("Signed CLI: logged out, personal print denied, isolated personal terminal, no inherited API/cloud, clean exit.")


if __name__=="__main__":
    main()
