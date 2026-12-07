# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run as an ordinary synthetic UID in a private mount and network namespace."""
import base64
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import time
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import codex_personal as personal

def main():
    assert set(os.listdir("/sys/class/net")) == {"lo"} and os.getuid()==65534
    assert personal.codex_adapter.available()
    scope=personal.VOLUME/str(os.getuid())
    pairs=[(str(uuid4()),str(uuid4())) for _ in range(2)]
    def query(pair):
        result=subprocess.run(["bash",str(Path(personal.__file__).with_name("codex-personal.sh")),"status",*pair],
                              capture_output=True,text=True,timeout=12)
        return result.stdout.strip()
    for i,(cid,ref) in enumerate(pairs):
        directory=scope/cid/ref
        directory.parent.mkdir(mode=0o700)
        directory.mkdir(mode=0o700)
        assert query((cid,ref))=="unverified"
        def encode(data):
            return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
        ident="synthetic-"+str(i)
        claims={"sub":ident,"exp":int(time.time())+600,"https://api.openai.com/auth":{"chatgpt_account_id":ident,"chatgpt_plan_type":"plus"}}
        marker=encode({"alg":"none","typ":"JWT"})+"."+encode(claims)+".Zml4dHVyZQ"
        with (directory/"auth.json").open("x") as f:
            json.dump({"auth_mode":"chatgpt","tokens":{"id_token":marker,"access_token":marker,"refresh_token":"fixture","account_id":ident}},f)
        assert query((cid,ref))=="signed_in"
    assert query((pairs[0][0],pairs[1][1]))=="unverified"
    primary,terminal=pty.openpty()
    try:
        proc=subprocess.run(["bash",str(Path(personal.__file__).with_name("codex-personal.sh")),"logout",*pairs[0]],
                            stdin=terminal,stdout=terminal,stderr=terminal,timeout=12)
        assert proc.returncode==0
    finally:
        os.close(terminal)
        os.close(primary)
    assert query(pairs[0])=="unverified" and query(pairs[1])=="signed_in"
    print("PASS pinned CLI, fresh processes, two isolated profiles, crossed references denied, logout in PTY isolated.")

if __name__=="__main__":
    os.umask(0o077)
    main()
