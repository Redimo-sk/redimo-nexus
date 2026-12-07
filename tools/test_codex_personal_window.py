# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""In a private mount namespace: the test wrapper is installed at the fixed launcher path."""
import os
import importlib.util
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

F=Path(__file__).resolve().parents[1]/"foundation"
sys.path.insert(0,str(F))
from terminal_workspace import WorkspaceStore,WorkspaceError
spec=importlib.util.spec_from_file_location("personal_control",F/"attach-personal-terminal.py")
control=importlib.util.module_from_spec(spec)
spec.loader.exec_module(control)

def main():
    uid=os.getuid()
    assert uid>=1000 and set(os.listdir("/sys/class/net"))=={"lo"}
    with tempfile.TemporaryDirectory() as h:
        base=Path(h)
        tmux=["/usr/bin/tmux","-f","/dev/null","-S",str(base/"server")]
        subprocess.run(tmux+["new-session","-d","-s","ordinary","-c",h,"/bin/sleep","50"],check=True)
        try:
            class Controller:
                def enrolled(self,wanted):return wanted==uid
                def request(self,wanted,op,**kwargs):
                    assert wanted==uid
                    with patch.object(control,"endpoint",return_value=(base,base/"server")):
                        worker=control.Windows()
                        worker.home=h
                        worker.env["HOME"]=h
                        return worker.operation(dict(op=op,**kwargs))
            ws=WorkspaceStore(base/"layout",Controller())
            generation,profile,request=(str(uuid4()) for _ in range(3))
            workshop=ws.prepare_codex(uid,generation,profile,"login",request)
            ident=workshop["workspace_id"]
            assert ws.prepare_codex(uid,generation,profile,"login",request)==workshop
            assert len(workshop["workspace"]["windows"])==1 and workshop["workspace"]["visible"]
            raw=base/"fixture-invocations"
            assert not raw.exists()
            ws.codex_allowed=lambda *args:False
            try: ws.attach(uid,ident,"codex_account")
            except WorkspaceError as denied: assert denied.status==403
            else:raise AssertionError
            assert not raw.exists()
            ws.codex_allowed=lambda *args:args==(uid,generation,profile,"login")
            argv=ws.attach(uid,ident,"codex_account")
            assert argv[-3:]==["attach-existing",ident,str(uid)]
            for _ in range(60):
                if raw.exists():break
                time.sleep(.025)
            assert raw.read_text().split()==["login",generation,profile]
            assert ws.attach(uid,ident,"codex_account")==argv
            assert raw.read_text().count("login")==1
            targets=subprocess.check_output(tmux+["list-sessions","-F","#{session_name}"],text=True).splitlines()
            assert set(targets)=={"ordinary","window-"+ident}
            ws.codex_allowed=lambda *args:False
            try: ws.attach(uid,ident,"codex_account")
            except WorkspaceError as denied: assert denied.status==403
            else:raise AssertionError
            print("PASS actual tmux: prepared selected window only; refused before PAM-channel attach; one fixed login argv; ordinary pane untouched; replay and revoked reattach checked.")
        finally:
            subprocess.run(tmux+["kill-server"],check=False)

if __name__=="__main__":main()
