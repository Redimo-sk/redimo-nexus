# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline native QA: run under a non-root identity with only loopback, after installing the pin."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import threading
from unittest.mock import patch
from uuid import uuid4
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'foundation'))
import bridge_link
import meta_api_native as native
import meta_bridge as m
import meta_k9_adapter as adapter
from provider_bridge import ProviderLink
from test_meta_bridge import Store, MODEL

class Service(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        assert self.path=='/muse-code/models'
        data=json.dumps({'data':[{'id':MODEL,'object':'model'}]}).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def do_POST(self):
        assert self.path=='/v1/responses'
        b=self.rfile.read(int(self.headers['Content-Length'])); v=json.loads(b); assert v['model']==MODEL and not v.get('tools')
        tag=self.server.tags[self.headers['Authorization']]; probe=b'only with the word OK' in b or b'single word OK' in b
        if b'QA-shared-message' in b: self.server.overlap.wait(15)
        if b'QA-second-only' in b: assert tag=='B'
        response='OK' if probe else 'reply-'+tag
        with self.server.guard: self.server.seen.append((tag, 'probe' if probe else 'work'))
        content={'type':'output_text','text':response,'annotations':[]};msg={'type':'message','id':'msg_local','role':'assistant','status':'completed','content':[content]}
        r={'id':'resp_local','object':'response','status':'completed','model':MODEL,'output':[msg],'usage':{'input_tokens':1,'output_tokens':1,'total_tokens':2}}
        events=[('response.created',dict(response=dict(r,output=[],status='in_progress'))),('response.output_item.added',dict(output_index=0,item=dict(msg,content=[],status='in_progress'))),('response.output_text.delta',dict(output_index=0,content_index=0,item_id=msg['id'],delta=response)),('response.output_text.done',dict(output_index=0,content_index=0,item_id=msg['id'],text=response)),('response.output_item.done',dict(output_index=0,item=msg)),('response.completed',dict(response=r))]
        payload=''.join('event: '+e+'\ndata: '+json.dumps(dict(fields,type=e,sequence_number=i))+'\n\n' for i,(e,fields) in enumerate(events)).encode()
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)


def main():
    if os.getuid()==0 or {n for _,n in socket.if_nameindex()}!={'lo'}:raise SystemExit('non-root offline Linux QA only')
    assert native.available() and not native.ready()
    print('INSTALLED pin/ownership verified, no account, zero turns',flush=True)
    with ThreadingHTTPServer(('127.0.0.1',0),Service) as http,tempfile.TemporaryDirectory() as state, \
            tempfile.TemporaryDirectory(dir='/dev/shm') as tmp,ExitStack() as stack,ThreadPoolExecutor(2) as pool:
        ks={k:'LLM|'+secrets.token_hex(18) for k in ('A','B')}; http.tags={'Bearer '+x:k for k,x in ks.items()};http.seen=[];http.guard=threading.Lock();http.overlap=threading.Barrier(2);threading.Thread(target=http.serve_forever,daemon=True).start();stack.callback(http.shutdown)
        stack.enter_context(patch.object(native,'RUNTIME',Path(tmp)));stack.enter_context(patch.object(native,'API',f'http://127.0.0.1:{http.server_port}/v1'));stack.enter_context(patch.dict(os.environ,{'META_API_KEY':'ambient-invalid-fixture'}))
        store=Store(); sel={};links={}; peers={}
        def gate(cur,t,agent,provider,mode,method,cid):
            v=store.rows.get(cid);return {'connection_id':cid,'dispatchable':True,'seat_id':v.seat} if v and (v.thread,v.agent,v.mode,v.method)==(t,agent,mode,method) else None
        stack.enter_context(patch.object(m.agent_readiness,'route_gate',gate))
        for i,k in enumerate(ks,1):
            s=sel[k]=m.Selection(str(uuid4()),i,str(uuid4()),77,k,i,*m.DIRECT,MODEL);store.rows[s.connection_id]=s
            b=peers[k]=bridge_link.MemoryBridge(s.session,s.connection_id);links[k]=ProviderLink.for_selection('meta',b,s,Path(state),store);stack.callback(links[k].close)
            b.deliver(10,'QA-shared-message')
            try:links[k].run_once()
            except bridge_link.BridgeError:pass
            else:raise AssertionError('unconnected accepted')
            try:links[k].connect_api(ks[k],api_consent=False)
            except native.ProviderError:pass
            else:raise AssertionError('unconsented accepted')
        assert not http.seen and not any(b.acked for b in peers.values())
        fs=[pool.submit(links[k].connect_api,ks[k],api_consent=True) for k in ks];assert all(f.result(50)=={'model':MODEL} for f in fs)
        assert sorted(http.seen)==[('A','probe'),('B','probe')] and not any(b.replies for b in peers.values());print('CONNECTED only after 2 authorized synthetic probes, no chat replies yet',flush=True)
        fs=[pool.submit(links[k].run_once) for k in ks];assert [f.result(50) for f in fs]==[1,1]
        assert all(peers[k].replies=={'10':'reply-'+k} for k in ks);links['A'].disconnect();peers['A'].deliver(11,'must-not-leave');peers['B'].deliver(12,'QA-second-only');
        try:links['A'].run_once()
        except bridge_link.BridgeError:pass
        else:raise AssertionError('disconnected A admitted')
        assert links['B'].run_once()==1 and '11' not in peers['A'].acked and peers['B'].replies=={'10':'reply-B','12':'reply-B'}
        assert sorted(http.seen)==sorted([('A','probe'),('B','probe'),('A','work'),('B','work'),('B','work')]);print('ANSWERED A/B same message concurrently, isolated origins/history, stale A not acknowledged, B alone answered next; 5/5 native calls',flush=True)
        # Real K9 adapter with the worker contract: private request file and one synthetic key on stdin.
        with patch.object(adapter,'WORK',Path(tmp)):
            request=Path(tmp)/'request-k9';request.touch(mode=0o600)
            for k,action in (('A','probe'),('B','work')):
                prompt='Reply with the single word OK.' if action=='probe' else 'QA-second-only'; cid='' if action=='probe' else sel[k].connection_id
                request.write_text(json.dumps({'model':MODEL,'prompt':prompt,'connection_id':cid}))
                assert adapter.run(action,MODEL,request,io.BytesIO((ks[k]+'\n').encode()))==('OK' if action=='probe' else 'reply-B')
            request.unlink()
        assert len(http.seen)==7; print('K9 stdin adapter probe + work 2/2; no external route, no live vault or subscription',flush=True)

if __name__=='__main__':main()
