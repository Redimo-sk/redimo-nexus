# SPDX-License-Identifier: AGPL-3.0-only
"""Loopback HTTP test of the actual Nexus handler with fixture identities and provider data."""
import contextlib, os, subprocess, sys, tempfile, threading, time, types, uuid
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'foundation'))
# Windows lacks these POSIX imports. No authentication or vault host is accessed.
if os.name=='nt':
    for name in ('grp','pwd','fcntl'):sys.modules.setdefault(name,types.ModuleType(name))
import nexus, terminal_access as term, claude_connection as seats, claude_manager as cm
import onboarding, lan_tls, agent_dispatch
A,B=(str(uuid.UUID(int=i)) for i in (1,2))
U=1107
def run():
    with tempfile.TemporaryDirectory() as td, contextlib.ExitStack() as stack:
        stage=Path(td)/'stage';stage.write_text('both')
        state=lambda:stage.read_text()
        # This marker is only a fixture matcher in a loopback process.
        marker='fixture-claude-r3-holder'
        browser=Mock();browser.uid.side_effect=lambda v:U if v==marker and state()!='unbound' else None
        browser.uid_for_digest.side_effect=lambda v,require_device=False:U if require_device and v==term.sha(marker) and state()!='unbound' else None
        db=Mock();db.schema_status.return_value={'state':'ok'}
        cur=Mock();cur.fetchone.return_value={'id':1};db.cursor.side_effect=lambda:contextlib.nullcontext(cur)
        def lease(cid,uid=None,**_):
            if uid!=U or cid not in (A,B) or (state()=='lost' and cid==A):raise seats.Unavailable('vault_unavailable')
            return {'connection':cid,'uid':U,'account_pin':('a' if cid==A else 'b')*64,'vault_version':1,'mount_id':2 if cid==A else 3}
        def observation(uid,cid,panel=False):
            if not panel:return None
            value=0 if cid==A else 37
            return {'at':int(time.time()),'binding':seats.usage_binding(lease(cid,uid)), 'evidence':('a' if cid==A else 'b')*32,
                    'rows':seats.usage_panel('Status Usage Stats\nCurrent week (all models)\n%d%% used'%value)}
        m=lambda obj,k,**kw:stack.enter_context(patch.object(obj,k,**kw))
        m(nexus,'OwnerStore',return_value=db);m(nexus,'BrowserSessions',return_value=browser)
        m(onboarding,'Onboarding');m(nexus,'OwnerAccess');m(nexus.qa_workspace,'Workspace').return_value.http.return_value=False
        m(nexus.risk_consent,'unix_actor',side_effect=lambda u:'unix:fixture' if u==U else None)
        m(nexus.risk_consent,'Consent').return_value.snapshot.return_value={'accepted':True}
        m(agent_dispatch,'maintenance',return_value=contextlib.nullcontext());m(lan_tls,'listener',return_value=contextlib.nullcontext())
        m(term,'installed',return_value=True);m(term,'manager_launcher',return_value='fixture-only')
        m(term.terminal_workspace.WorkspaceStore,'available',return_value=False)
        m(seats,'roster',side_effect=lambda uid:{A:{'label':'QA A'},B:{'label':'QA B'}} if uid==U else {})
        m(seats,'lease',side_effect=lease)
        m(cm,'status',side_effect=lambda uid,cid:{'login_state':'ready','reported_at':int(time.time()),'local_hold':False})
        m(cm,'_usage_read',side_effect=observation)
        class QA(ThreadingHTTPServer):
            nexus_https=True  # TLS transport is not under test; the socket is loopback-only.
            terminal_origin='https://qa.invalid'
            def serve_forever(self):
                assert self.server_address[0]=='127.0.0.1'
                thread=threading.Thread(target=super().serve_forever,daemon=True);thread.start()
                try:
                    subprocess.run(['node',str(ROOT/'tools/test_claude_r3_card.cjs'),str(self.server_port),str(stage)],check=True,timeout=60)
                finally:
                    self.shutdown();thread.join(3)
        m(nexus,'ThreadingHTTPServer',new=QA)
        m(sys,'argv',new=['nexus.py','--no-browser','--mariadb-socket','unused-qa-store','--owner-socket','unused-qa-owner','--data',td])
        nexus.main()
if __name__=='__main__':run()
