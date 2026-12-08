#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Short, unprivileged Linux handoff tests. No network, DB, login, provider or tool automation.
Pass the path to the exact companion registrar module. Positive admission is synthetic.
"""
import contextlib
import dataclasses
import importlib.util
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"foundation"))
import bridge_link as client

SESSION="11111111-2222-4333-8444-555555555555"
CONN="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
PEER="9f0e8d7c-0000-4000-8000-000000000001"
registrar_file=os.environ["NEXUS_QA_REGISTRAR_PY"]
spec=importlib.util.spec_from_file_location("local_bridge_registrar",registrar_file)
reg=importlib.util.module_from_spec(spec);sys.modules[spec.name]=reg;spec.loader.exec_module(reg)
start=reg.ApprovedStart("claude","confirmed-project-lease",1,CONN,3,1,4,"holder","qa-worker",SESSION)

def product_worker(path,trace):
 # Keep the actual 0064 startup, MCP Server, validation and response serialization. Only DB is synthetic.
 spec=importlib.util.spec_from_file_location("qa_addressed_messages",path)
 mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
 class DB:
  def __init__(self,*args):self.ack=False;self.answered=False
  def connect(self):return self
  def close(self):pass
  def query(self,ch,q,params):
   assert ch is self and "CONNECTION_ID()" in q and "GET_LOCK" in q
   return [{"peer":4243,"held":1}]
  def call(self,ch,op,params):
   assert ch is self
   with open(trace,"a") as out:out.write(op+"\n")
   if op=="bridge_read":
    if params!=(SESSION,CONN,0):return []
    return [{"position_id":1,"message_id":5,"text":"fixture"}]
   assert params[:3]==[5,CONN,SESSION]
   if op=="bridge_ack":self.ack=True;return [{"state":"received","message_id":5}]
   assert op=="bridge_reply" and self.ack and params[3]=="fixture reply"
   self.answered=True;return [{"state":"answered","message_id":5}]
 mod.Database=DB;os.environ["NEXUS_LEASE_SESSION"]=SESSION
 sys.argv=[str(path),"--connection-id",CONN]
 with patch.object(mod.os,"getuid",return_value=13131),patch.object(mod.pwd,"getpwuid",return_value=SimpleNamespace(pw_name="qa-worker")):
  return mod.main()

WORKER=r"""
import json,sys
trace=sys.argv[1]
def event(s):
 with open(trace,'a') as f:f.write(s+'\n')
def reply(msg):print(json.dumps(msg),flush=True)
sys.stderr.write('bridge_peer 4242 9f0e8d7c-0000-4000-8000-000000000001\n');sys.stderr.flush()
for line in sys.stdin:
 m=json.loads(line);method=m['method'];event(method)
 if method=='initialize':
  sys.stderr.write('fixture diagnostic after registration\n');sys.stderr.flush()
  if sys.argv[2]=='hang':
   import time;time.sleep(3);continue
  reply({'jsonrpc':'2.0','id':m['id'],'result':{'protocolVersion':'2025-06-18' if sys.argv[2]!='old' else 'old','capabilities':{'tools':{}}}})
 elif method=='tools/call':
  a=m['params']['arguments'];tool=m['params']['name'];event(tool)
  assert a['connection_id']=='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
  if tool=='bridge_read':
   b={'message':{'message_id':'5','text':'fixture'},'after_id':'11111111-2222-4333-8444-555555555555:1'}
  else:
   assert a['session_id']=='11111111-2222-4333-8444-555555555555' and a['message_id']=='5'
   b={'state': 'received' if tool=='bridge_ack' else 'answered','message_id':'5'}
  reply({'jsonrpc':'2.0','id':m['id'],'result':{'structuredContent':b}})
"""
class Fixture(unittest.TestCase):
 def setUp(self):
  self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
  self.tmp=Path(self.stack.enter_context(tempfile.TemporaryDirectory()));self.track=self.tmp/'events'
  self.track.touch();self.fx=self.tmp/'worker.py';self.fx.write_text(WORKER)
  self.provider=self.process([sys.executable,'-I','-c','import sys;sys.stdin.buffer.read()'])
  self.seen=[];self.ended=threading.Event()
 def process(self,argv):
  p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
  def finish():
   try:
    if p.poll() is None:p.terminate()
    p.wait(4)
   finally:
    for s in (p.stdin,p.stdout,p.stderr):s.close()
  self.stack.callback(finish);return p
 def worker(self,mode='ok'):
  self.proc=self.process([sys.executable,'-I',str(self.fx),str(self.track),mode]);return self.proc
 @contextlib.contextmanager
 def grant(self,ctx,h,w):
  if ctx!=getattr(self,'approved',start) or h is not self.provider or w is not self.proc:raise reg.Unavailable('bridge_unavailable')
  self.seen.append(reg.handshake(w,time.monotonic()+1)) # actual 5848d28a parser on private pipe
  try:yield self.ended
  finally:self.ended.set()
 def guard(self):
  return patch.object(reg,'registered',self.grant)
 def test_manual_single_reader_and_scope_exit(self):
  w=self.worker()
  with self.guard(),patch.object(client.BridgeStdio,'_read_peer',side_effect=AssertionError('second reader')),patch.object(subprocess,'Popen',side_effect=AssertionError('second child')):
   with client.registered_stdio(start,self.provider,w,timeout=1) as b:
    self.assertIs(b.proc,w);self.assertIsNone(b.peer);self.assertEqual(self.seen,[(4242,PEER)])
    self.assertEqual(w.stderr.readline(),b'fixture diagnostic after registration\n')
    self.assertEqual((b.session,b.connection),(SESSION,CONN))
    with self.assertRaises(AttributeError):b.connection='replacement'
    with self.assertRaises(AttributeError):b.proc=self.provider
    msg,cursor=b.read('0');self.assertEqual((msg,cursor),({'message_id':'5','text':'fixture'},SESSION+':1'))
    self.assertEqual(b.ack('5')['state'],'received');self.assertEqual(b.reply('5','fixture reply')['state'],'answered')
   with self.assertRaisesRegex(client.BridgeError,'^bridge_channel$'):b.read('0')
  self.assertIsNone(w.poll());self.assertIsNone(self.provider.poll());self.assertFalse(w.stdin.closed)
  self.assertEqual(self.track.read_text().splitlines(),['initialize','notifications/initialized','tools/call','bridge_read','tools/call','bridge_ack','tools/call','bridge_reply'])
 def test_registered_grok_uses_original_worker_channel(self):
  self.approved=dataclasses.replace(start,provider='grok',authority=reg.GROK_AUTHORITY)
  w=self.worker()
  with self.guard(),client.registered_stdio(self.approved,self.provider,w,timeout=1) as b:
   self.assertEqual(b.read('0')[0]['message_id'],'5')
   self.assertEqual(b.ack('5')['state'],'received')
   self.assertEqual(b.reply('5','fixture reply')['state'],'answered')
  self.assertEqual(self.seen,[(4242,PEER)])
 def test_denial_sends_no_mcp_operation(self):
  w=self.worker()
  with self.guard():
   for wrong in [dataclasses.replace(start,provider='grok'),dataclasses.replace(start,session=CONN),dataclasses.replace(start,generation=4)]:
    with self.assertRaises(reg.Unavailable),client.registered_stdio(wrong,self.provider,w):pass
  self.assertEqual(self.seen,[]);self.assertEqual(self.track.read_text(),'')
 def test_original_0064_worker_and_mcp_server(self):
  self.proc=self.process([sys.executable,"-IB",__file__,"--fixture-worker",str(Path(registrar_file).with_name("addressed_message_bridge.py")),str(self.track)])
  with self.guard(),client.registered_stdio(start,self.provider,self.proc,timeout=2) as b:
   m,c=b.read("0");self.assertEqual((m,c),({"message_id":"5","text":"fixture"},SESSION+":1"))
   self.assertEqual(b.ack("5"),{"message_id":"5","state":"received"})
   self.assertEqual(b.reply("5","fixture reply"),{"message_id":"5","state":"answered"})
   self.assertEqual(b.read(c),(None,c))
  self.assertEqual([x[0] for x in self.seen],[4243])
  self.assertEqual(self.track.read_text().splitlines(),["bridge_read","bridge_ack","bridge_reply","bridge_read"])
 def test_actual_registrar_rejects_unregistered_caller(self):
  import pwd
  self.assertNotEqual(pwd.getpwuid(os.getuid()).pw_name,reg.REGISTRAR)
  with self.assertRaises(reg.Unavailable),client.registered_stdio(start,self.provider,self.worker()):pass
  self.assertEqual(self.track.read_text(),'')
 def test_grant_withdrawal_stops_next_operation(self):
  w=self.worker()
  with self.guard(),client.registered_stdio(start,self.provider,w,timeout=1) as b:
   b.read('0');self.ended.set()
   with self.assertRaisesRegex(client.BridgeError,'^bridge_channel$'):b.ack('5')
  self.assertNotIn('bridge_ack',self.track.read_text())
 def test_original_holder_exit_stops_next_read(self):
  w=self.worker()
  with self.guard(),client.registered_stdio(start,self.provider,w,timeout=1) as b:
   self.provider.terminate();self.provider.wait(2)
   with self.assertRaisesRegex(client.BridgeError,'^bridge_channel$'):b.read('0')
  self.assertNotIn('tools/call',self.track.read_text())
 def test_silent_live_worker_timeout_before_any_tool(self):
  w=self.worker('hang');begin=time.monotonic()
  with self.guard(),self.assertRaisesRegex(client.BridgeError,'^bridge_timeout$'),client.registered_stdio(start,self.provider,w,timeout=.3):pass
  self.assertLess(time.monotonic()-begin,2);self.assertIsNone(w.poll());self.assertEqual(self.track.read_text().splitlines(),['initialize'])
 def test_incompatible_protocol_has_no_tools(self):
  with self.guard(),self.assertRaisesRegex(client.BridgeError,'^bridge_protocol$'),client.registered_stdio(start,self.provider,self.worker('old'),timeout=1):pass
  self.assertEqual(self.track.read_text().splitlines(),['initialize'])
if __name__=='__main__':
 if sys.argv[1:2]==["--fixture-worker"]:raise SystemExit(product_worker(*sys.argv[2:4]))
 unittest.main(verbosity=2)
