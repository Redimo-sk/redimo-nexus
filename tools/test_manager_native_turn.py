"""Isolated QA: real vendor process + real scoped MCP/DB, with a synthetic model and account report."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import tempfile
import threading
import uuid


def turn(binary, config, task, expected_digest):
    import socket
    # The parent also compares the namespace inode before starting the private MariaDB.
    if [name for _,name in socket.if_nameindex()] != ['lo']:
        raise RuntimeError('private loopback-only network required')
    with open(binary,'rb') as file:
        assert hashlib.file_digest(file,'sha256').hexdigest() == '4c00839cf46beb2b38ec310105f2d538f7f9321fe46c636299b74bcab94626b1'
    seen=[]
    name='mcp__nexus__pickup_public'
    class Reply(BaseHTTPRequestHandler):
        def log_message(self,*unused):
            pass
        def do_POST(self):
            if self.path.split('?')[0]!='/v1/messages':
                self.send_error(404);return
            size=int(self.headers.get('Content-Length',0))
            assert 0<size<=4*1024*1024
            req=json.loads(self.rfile.read(size))
            blocks=[b for message in req['messages'] for b in message['content'] if isinstance(b,dict)]
            result=next((b for b in blocks if b.get('type')=='tool_result' and b.get('tool_use_id')=='toolu_local'),None)
            if result is None and not seen:
                assert name in [t['name'] for t in req.get('tools',[])]
                seen.append('asked')
                block=dict(type='tool_use',id='toolu_local',name=name,input={})
                delta=dict(type='input_json_delta',partial_json=json.dumps(dict(task_id=task)))
                stop='tool_use'
            elif result and seen==['asked']:
                assert not result.get('is_error') and expected_digest in json.dumps(result['content'])
                seen.append('received')
                block=dict(type='text',text='')
                delta=dict(type='text_delta',text='QA complete')
                stop='end_turn'
            else:
                self.send_error(409);return
            msg=dict(id='msg_'+uuid.uuid4().hex,type='message',role='assistant',model=req['model'],
                     content=[],stop_reason=None,stop_sequence=None,usage=dict(input_tokens=2,output_tokens=0))
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            for typ,data in [
                ('message_start',dict(message=msg)),
                ('content_block_start',dict(index=0,content_block=block)),
                ('content_block_delta',dict(index=0,delta=delta)),
                ('content_block_stop',dict(index=0)),
                ('message_delta',dict(delta=dict(stop_reason=stop,stop_sequence=None),usage=dict(output_tokens=1))),
                ('message_stop',{})]:
                self.wfile.write(('event: '+typ+'\ndata: '+json.dumps(dict(type=typ,**data))+'\n\n').encode())
    with ThreadingHTTPServer(('127.0.0.1',0),Reply) as server,tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        self_url='http://127.0.0.1:'+str(server.server_port)
        env=dict(HOME=tmp,CLAUDE_CONFIG_DIR=tmp,PATH='/usr/bin:/bin',LANG='C.UTF-8',
                 DISABLE_NON_ESSENTIAL_MODEL_CALLS='1',ANTHROPIC_MAX_RETRIES='0',
                 ANTHROPIC_API_KEY=secrets.token_hex(18),ANTHROPIC_BASE_URL=self_url)
        if os.environ.get('NEXUS_LEASE_SESSION'):
            env['NEXUS_LEASE_SESSION']=os.environ['NEXUS_LEASE_SESSION']   # expands ${NEXUS_LEASE_SESSION} in the config
        argv=[binary,'-p','--model','claude-sonnet-4-6','--strict-mcp-config','--mcp-config',json.dumps(config),
              '--tools','','--allowedTools',name,'--','Read the approved synthetic assignment using its configured tool.']
        proc=subprocess.Popen(argv,cwd=tmp,env=env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,start_new_session=True)
        try:
            output=proc.communicate(timeout=50)[0]
            assert proc.returncode==0 and b'QA complete' in output and seen==['asked','received'],(proc.returncode,seen)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            server.shutdown();worker.join()
