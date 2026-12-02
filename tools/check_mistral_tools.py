#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run inside an isolated Linux network namespace with loopback up and no uplink.

Usage: python3 check_mistral_tools.py /path/to/official/bin/vibe
Only the local TLS fixture and a disposable synthetic key are used.
"""
import argparse
import json
import os
import socket
import sys
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EXPECTED = {"search_tool_functions", "run_typescript", "read_file", "write_file", "edit", "bash", "skill"}

CONFIG = """active_model="nexus"
allowed_models=["mistral-vibe-cli-latest"]
enable_connectors=false
enable_mcp=false
enable_builtin_models=false
enable_model_catalog=false
enable_subagents=false
enable_update_checks=false
enable_auto_update=false
enable_telemetry=false
enable_otel=false
enable_background_processes=false
enable_pr_monitoring=false
disabled_tools=["*"]
disabled_plugins=["*"]
disabled_skills=["*"]
agent_max_output_tokens=128
output_limit_retries=0
api_retry_max_elapsed_time=0
[[providers]]
name="mistral"
backend="mistral"
api_base="https://api.mistral.ai/v1"
preserve_api_base=true
api_key_env_var="MISTRAL_API_KEY"
[[models]]
alias="nexus"
name="mistral-vibe-cli-latest"
provider="mistral"
"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['content-length'])))
        if self.path != '/v1/chat/completions' or data.get('model') != 'mistral-vibe-cli-latest':
            self.send_error(400)
            return
        self.server.inventory.append({t['function']['name'] for t in data.get('tools', [])})
        frame = {'id': 'probe', 'model': data['model'], 'object': 'chat.completion.chunk', 'created': 1}
        def event(delta, stop):
            usage = {'usage': {'prompt_tokens': 5, 'completion_tokens': 1, 'total_tokens': 6}} if stop else {}
            return 'data: ' + json.dumps({**frame, **usage, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': stop}]}) + '\n\n'
        reply = (event({'role':'assistant','content':'OK'},None) + event({'content':''},'stop') + 'data: [DONE]\n\n').encode()
        if self.server.request_lookup:
            self.server.request_lookup = False
            # A normal, read-only catalogue lookup. It never requests a file or a command.
            call = {'index': 0, 'id': 'fixture-lookup', 'type': 'function', 'function': {
                'name': 'search_tool_functions', 'arguments': json.dumps({'mode':'best_match','query':'fixture'})}}
            reply = (event({'role':'assistant','tool_calls':[call]},None)
                     + event({},'tool_calls') + 'data: [DONE]\n\n').encode()
        for message in data.get('messages', []):
            if message.get('role') == 'tool':
                self.server.tool_response = message.get('content')
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Content-Length',str(len(reply)))
        self.end_headers()
        self.wfile.write(reply)


def probe(binary, root):
    cert, key = root / 'ca.pem', root / 'ca.key'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',key,'-out',cert,
                    '-subj','/CN=Acceptance', '-addext','subjectAltName=DNS:api.mistral.ai','-days','1'],
                   check=True, stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    with ThreadingHTTPServer(('127.0.0.1',443),Handler) as server:
        server.inventory = []
        server.request_lookup = False
        server.tool_response = None
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert,key)
        server.socket = ctx.wrap_socket(server.socket,server_side=True)
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            for index, flags in enumerate(([], ['--enabled-tools','re:^$'],
                    [v for name in sorted(EXPECTED) for v in ['--disabled-tools',name]],
                    ['--agent','nexus-text'])):
                home = root / f'home-{index}'
                config = home / '.vibe'
                config.mkdir(parents=True)
                work = root / f'work-{index}'
                work.mkdir()
                (config / 'config.toml').write_text(CONFIG.format(port=server.server_port))
                if index == 3:
                    agents = config / 'agents'
                    agents.mkdir()
                    policy = ''.join(f'\n[tools.{tool}]\npermission="never"\n' for tool in sorted(EXPECTED))
                    (agents / 'nexus-text.toml').write_text(
                        'display_name="Nexus text"\nenabled_tools=["nexus_nonexistent_tool"]\n'
                        'disabled_tools=["*"]\n' + policy)
                    (agents / 'ask.toml').write_text(policy)
                env = {'HOME':str(home),'VIBE_HOME':str(config),'PATH':f'{binary.parent}:/usr/bin:/bin',
                       'LANG':'C.UTF-8','SSL_CERT_FILE':str(cert),'REQUESTS_CA_BUNDLE':str(cert),
                       'MISTRAL_API_KEY':'synthetic-only','XDG_CONFIG_HOME':str(home/'.config'),'TMPDIR':str(home)}
                if subprocess.check_output([binary,'--version'],cwd=work,env=env,timeout=10).strip()!=b'vibe 3.2.0':
                    raise RuntimeError('Unexpected Vibe build')
                result = subprocess.run([binary,*flags,'-p','--model','nexus','--disabled-tools','*',
                                         '--output','text','--max-turns','1','--time-limit','15'],
                                        cwd=work,env=env,input=b'Reply only OK',capture_output=True,timeout=30)
                if result.returncode or result.stdout.strip()!=b'OK' or len(server.inventory)!=index+1:
                    raise RuntimeError(f'Synthetic turn returned {result.returncode}, submissions={len(server.inventory)}')
                observed = server.inventory[-1]
                if observed != EXPECTED:
                    raise RuntimeError('Tool inventory changed: repeat native acceptance review')
                print(f'Profile {index+1}: {len(observed)} tools advertised; Nexus dispatch remains disabled.')
            server.request_lookup = True
            result = subprocess.run([binary,'--agent','nexus-text','-p','--model','nexus',
                                     '--output','text','--max-turns','2','--time-limit','20'],
                                    cwd=work,env=env,input=b'Reply only OK',capture_output=True,timeout=35)
            if result.returncode or server.request_lookup or server.tool_response is None:
                raise RuntimeError(f'Native lookup observation incomplete (exit {result.returncode})')
            observation = str(server.tool_response)
            if "relevantFunctionCount: 0" not in observation or "No matching tool functions" not in observation:
                raise RuntimeError("Named-profile lookup behavior changed; repeat review before enabling dispatch.")
            print("Named profile executed the read-only catalogue lookup and returned zero matches.")
        finally:
            server.shutdown()
            worker.join(timeout=3)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not args.inside:
        # The isolated child is the only process that mounts the synthetic hosts file.
        os.execv('/usr/bin/unshare', ['unshare','--mount','--net','--fork',sys.executable,
                 str(Path(__file__).resolve()),str(args.binary.resolve(strict=True)),'--inside'])
    if os.stat('/proc/self/ns/mnt').st_ino == os.stat('/proc/1/ns/mnt').st_ino:
        raise SystemExit('Private mount namespace required')
    subprocess.run(['/usr/bin/mount','--make-rprivate','/'],check=True)
    subprocess.run(['ip','link','set','lo','up'],check=True)
    if {name for _, name in socket.if_nameindex()} != {'lo'}:
        raise SystemExit('Run in an isolated network namespace with loopback only.')
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        hosts = Path(tmp) / 'hosts'
        hosts.write_text('127.0.0.1 localhost api.mistral.ai\n')
        subprocess.run(['/usr/bin/mount','--bind',hosts,'/etc/hosts'],check=True)
        try:
            probe(args.binary.resolve(strict=True), Path(tmp))
        finally:
            subprocess.run(['/usr/bin/umount','/etc/hosts'],check=True)
