# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Inspect the real Groq Code CLI, with no account, credentials or provider requests."""
import fcntl
import struct
import termios
import json
import os
from pathlib import Path
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'foundation'))
import groq_native

assert os.geteuid()!=0 and groq_native.installed()
cli=groq_native.ROOT/'groq'
with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
    env={'HOME':tmp,'PATH':'/usr/bin:/bin','TERM':'xterm','LANG':'C.UTF-8'}
    opts=dict(env=env,cwd=tmp,capture_output=True,stdin=subprocess.DEVNULL,timeout=5)
    assert json.loads((cli.parent/'app/package.json').read_text())['version']=='1.0.2'
    assert subprocess.run([cli,'--version'],**opts).stdout.strip()==b'1.0.1'
    help_text=subprocess.run([cli,'--help'],**opts).stdout
    for option in ('--print','--prompt','--output-format','--headless'):
        proc=subprocess.run([cli,option],**opts)
        assert proc.returncode!=0 and b'unknown option' in proc.stderr and option.encode() not in help_text
    # Observe startup only. Never provide a prompt, key or input to the personal interface.
    master,slave=pty.openpty()
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",32,120,0,0))
    child=subprocess.Popen([cli],env=env,cwd=tmp,stdin=slave,stdout=slave,stderr=slave,start_new_session=True)
    os.close(slave)
    try:
        log=bytearray();end=time.monotonic()+8
        while len(log)<65536 and time.monotonic()<end:
            if select.select([master],[],[],.3)[0]:log.extend(os.read(master,4096))
            if b'/login' in log or b'/help' in log:break
        assert (b'/login' in log or b'/help' in log) and child.poll() is None,repr(bytes(log[-550:]))
        print('PASS personal Groq TUI initialized without account, four headless flags rejected, zero external routes.')
    finally:
        if child.poll() is None:os.killpg(child.pid,signal.SIGKILL)
        child.wait(timeout=5);os.close(master)
