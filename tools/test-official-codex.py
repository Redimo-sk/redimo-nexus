# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only in a disposable Linux network + mount namespace (test-official-codex.sh)."""
import ctypes
import base64
from datetime import datetime,timezone
import gzip
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
import subprocess
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch

import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import codex_adapter as cli
import provider_observations
import re
import manager_bootstrap


def test(approved_pilot=None,reviewed_pair=None):
    assert [line.split(':',1)[0].strip() for line in Path('/proc/net/dev').read_text().splitlines() if ':' in line]==['lo']
    assert cli.available()
    requests=[]
    usage_reads=[]
    rejected_seen=set()
    synthetic="fixture-not-a-provider-credential"
    jwt=""
    class Fixture(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            if self.path != "/backend-api/wham/usage":
                self.send_error(404)
                return
            usage_reads.append(self.headers.get("authorization") == "Bearer " + jwt)
            payload = {"plan_type":"plus", "user_id":"private-fixture",
                       "rate_limit":{"allowed":True, "limit_reached":False,
                                     "primary_window":{"used_percent":47, "limit_window_seconds":18000,
                                                       "reset_after_seconds":600, "reset_at":1900000000}}}
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())
        def do_POST(self):
            data=self.rfile.read(int(self.headers['content-length']))
            if self.headers.get("content-encoding")=="gzip": data=gzip.decompress(data)
            if self.headers.get("content-encoding")=="zstd":
                lib=ctypes.CDLL("libzstd.so.1")
                out=ctypes.create_string_buffer(1024*1024)
                lib.ZSTD_decompress.restype=ctypes.c_size_t
                size=lib.ZSTD_decompress(out,len(out),data,len(data))
                assert size<=len(out)
                data=out.raw[:size]
            payload=json.loads(data)
            requests.append((self.path,self.headers.get('authorization')=='Bearer '+synthetic,self.headers.get('authorization')=='Bearer '+jwt,payload))
            probe="Connection check. Respond with the word OK." in json.dumps(payload.get("input"))
            if self.headers.get("authorization") in ("Bearer fixture-denied","Bearer fixture-quota"):
                quota=self.headers.get("authorization")=="Bearer fixture-quota"
                rejected_seen.add("insufficient_quota" if quota else "invalid_api_key")
                self.send_response(429 if quota else 401)
                self.send_header("Content-Type","application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error":{"type":"insufficient_quota" if quota else "invalid_api_key",
                    "code":"insufficient_quota" if quota else "invalid_api_key","message":"Synthetic rejection"}}).encode())
                return
            if "synthetic server failure" in json.dumps(payload.get("input")):
                self.send_error(503)
                return
            if "synthetic uncertain turn" in json.dumps(payload.get("input")):
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                return
            answer="OK" if probe else "Local plan."
            if self.headers.get("authorization")=="Bearer fixture-unconfirmed":
                rejected_seen.add("unexpected_probe_answer")
                answer="MAYBE"
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.end_headers()
            events=[
                {"type":"response.created","response":{"id":"fixture"}},
                {"type":"response.output_item.added","output_index":0,"item":{"id":"m","type":"message","role":"assistant","content":[]}},
                {"type":"response.output_item.done","output_index":0,"item":{"id":"m","type":"message","role":"assistant","content":[{"type":"output_text","text":answer}]}},
                {"type":"response.completed","response":{"id":"fixture","status":"completed","output":[]}}]
            for event in events:
                self.wfile.write(("data: "+json.dumps(event)+"\n\n").encode())
    server=ThreadingHTTPServer(('127.0.0.1',0),Fixture)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
            cli.ROOT=Path(tmp)/'codex'
            cli.ROOT.mkdir(mode=0o700)
            launch=subprocess.Popen
            def fixture_launch(args,*extra,**kw):
                if args[0]==cli.BINARY:
                    env=kw['env']
                    assert not any(key in env for key in ('OPENAI_API_KEY','OPENAI_BASE_URL','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY'))
                    if 'exec' in args:
                        assert 'model_provider="openai"' in args or 'model_provider="nexus_verified_openai"' in args
                        api='forced_login_method="api"' in args
                        official="https://api.openai.com/v1" if api else "https://chatgpt.com/backend-api/codex"
                        route=f'openai_base_url="{official}"'
                        assert route in args and 'chatgpt_base_url="https://chatgpt.com/backend-api"' in args
                        prefix="/v1" if api else "/fixture-chat"
                        args=[f'openai_base_url="http://127.0.0.1:{server.server_port}{prefix}"' if v==route else v for v in args]
                        args=[f'chatgpt_base_url="http://127.0.0.1:{server.server_port}/backend-api"' if v=='chatgpt_base_url="https://chatgpt.com/backend-api"' else v for v in args]
                        single_route=f'model_providers.nexus_verified_openai.base_url="{official}"'
                        if single_route in args:
                            args=[f'model_providers.nexus_verified_openai.base_url="http://127.0.0.1:{server.server_port}{prefix}"' if v==single_route else v for v in args]
                return launch(args,*extra,**kw)
            with patch.object(subprocess,'Popen',side_effect=fixture_launch):
                assert not cli.ready() and not cli.ready('api')
                try: cli.connect_api(synthetic,'gpt-5.4')
                except ValueError: pass
                else: raise AssertionError('missing probe consent')
                assert not requests
                cli.connect_api(synthetic,'gpt-5.4',api_consent=True)
                assert cli.ready('api') and not cli.ready('subscription')
                old=cli._api_session[0].name
                assert not (cli.ROOT/'home'/'auth.json').exists()
                assert cli.plan('Return the public synthetic plan.',mode='api')=='Local plan.'
                assert len(requests)==2
                assert "Connection check. Respond with the word OK." in json.dumps(requests[0][3]["input"])
                print("Verified official API route",flush=True)
                path,auth,sub_auth,request=requests[1]
                assert path=='/v1/responses' and auth and not sub_auth and request['model']=='gpt-5.4'
                assert request.get('tools',[])==[] and 'Return the public synthetic plan.' in json.dumps(request['input'])
                cli.disconnect('subscription')
                assert cli.ready('api') and Path(old).exists()
                cli.connect_api(synthetic,'gpt-5.4',api_consent=True)
                assert not Path(old).exists() and cli.ready('api')
                # Build a synthetic ChatGPT token fixture in the *other* tmpfs home.
                # No account or issuer is contacted; check only the pinned CLI's mode classification.
                cli._context()
                def encoded(value):
                    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=')
                jwt=encoded({'alg':'none','typ':'JWT'})+'.'+encoded({
                    'sub':'local-subscription-fixture','exp':int(time.time())+3600,
                    'https://api.openai.com/auth':{'chatgpt_account_id':'local-fixture','chatgpt_plan_type':'plus'}
                })+'.Zml4dHVyZQ'
                credential=cli.ROOT/'home'/'auth.json'
                credential.write_text(json.dumps({'auth_mode':'chatgpt','OPENAI_API_KEY':None,'tokens':{
                    'id_token':jwt,'access_token':jwt,'refresh_token':'synthetic-local-only','account_id':'local-fixture'},
                    'last_refresh':datetime.now(timezone.utc).isoformat()}))
                credential.chmod(0o600)
                assert cli.ready('subscription') and cli.ready('api')
                with patch.object(cli, "_CHATGPT_BASE", f"http://127.0.0.1:{server.server_port}/backend-api"):
                    measured = provider_observations.collect("codex", "subscription")
                    assert measured["status"] == "observed", (measured, usage_reads)
                    assert measured["windows"] == [{"window_key":"primary", "used_percent":47,
                                                    "window_minutes":300, "resets_at":1900000000}], measured
                    assert usage_reads == [True] and len(requests) == 3
                assert cli.plan('Return this second public plan.',mode='subscription')=='Local plan.'
                assert len(requests)==4
                sub_path,using_api,using_subscription,sub_request=requests[3]
                assert sub_path in ("/fixture-chat/responses","/backend-api/codex/responses")
                assert using_subscription and not using_api and sub_request.get('tools',[])==[]
                for mode in ("api","subscription"):
                    count=len(requests)
                    assert cli.plan("Public synthetic single turn",mode,single_attempt=True)=="Local plan."
                    try: cli.plan("synthetic uncertain turn",mode,single_attempt=True)
                    except RuntimeError: pass
                    else: raise AssertionError("incomplete stream accepted")
                    try: cli.plan("synthetic server failure",mode,single_attempt=True)
                    except RuntimeError: pass
                    else: raise AssertionError("503 accepted")
                    observed=requests[count:]
                    assert len(observed)==3, (mode,len(observed))
                    assert all(r[1]==(mode=="api") and r[2]==(mode=="subscription") and r[3].get("tools",[])==[] for r in observed)
                seed=Path(cli.__file__).with_name("manager-bootstrap.sql").read_text()
                guide,task=re.search(r"VALUES \(1,'([^']*)','([^']*)','[0-9a-f]{64}'",seed).groups()
                pilot=guide+"\n\n"+task
                assert manager_bootstrap.is_public_brief(pilot)
                count=len(requests)
                assert cli.execute_public_pilot(pilot,"subscription","chatgpt_device")=="Local plan."
                sent=requests[-1][3]
                assert any(part.get("text")==pilot for entry in sent["input"] for part in entry.get("content",[]) if isinstance(part,dict))
                assert not sent.get("tools")
                for text,mode,method in ((pilot+" ","subscription","chatgpt_device"),(pilot,"api","openai_api"),
                                         (pilot,"api","chatgpt_device"),(pilot,"subscription","openai_api")):
                    try: cli.execute_public_pilot(text,mode,method)
                    except ValueError: pass
                    else: raise AssertionError("invalid pilot accepted")
                assert len(requests)==count+1
                print("PASS pinned public pilot exact wire bytes, subscription only, one request, zero tools")
                print("PASS both routes: successful turn, incomplete stream, and 503, one request per turn.",flush=True)
                if approved_pilot:
                    before=len(requests)
                    approved_pilot()
                    assert len(requests)==before+1
                    route,api,subscription,body=requests[-1]
                    assert subscription and not api and not body.get("tools")
                    assert any(part.get("text")==pilot for entry in body["input"] for part in entry.get("content",[]) if isinstance(part,dict))
                    print("PASS one wire request for the committed K1 attempt via official subscription CLI")
                if reviewed_pair:
                    submit, approved, withheld = reviewed_pair
                    before = len(requests)
                    submit()
                    assert len(requests) == before + 2
                    for (_, api, subscription, body), text in zip(requests[before:], (approved, "synthetic server failure")):
                        assert subscription and not api and not body.get("tools")
                        texts=[p.get("text") for entry in body["input"] for p in entry.get("content",[]) if isinstance(p,dict)]
                        assert text in texts and withheld not in json.dumps(body)
                    print("PASS pinned Codex: each approved question sent once even on 503; no original text, no tools")
                for rejected in ("fixture-denied","fixture-quota","fixture-unconfirmed"):
                    try: cli.connect_api(rejected,'gpt-5.4',api_consent=True)
                    except RuntimeError as err: assert rejected not in str(err)
                    else: raise AssertionError('rejected account installed')
                    assert not cli.ready('api') and cli.ready('subscription')
                    assert not list(Path(tmp).glob("codex-api-*"))
                cli.disconnect('api')
                assert cli.ready('subscription') and not cli.ready('api')
                assert credential.is_file()
                cli.disconnect('subscription')
                assert not cli.ready('api') and not cli.ready('subscription')
                for mode in ('subscription','api','other'):
                    try: cli.plan('example',mode)
                    except (RuntimeError,ValueError): pass
                    else: raise AssertionError('unconfigured mode used')
                assert len(requests)>=7
                assert rejected_seen=={"invalid_api_key","insufficient_quota","unexpected_probe_answer"}
            fake=Path(tmp)/'unsafe-link'
            fake.symlink_to(cli.BINARY)
            with patch.object(cli,'BINARY',str(fake)):
                assert not cli.available()
    finally:
        server.shutdown()
        server.server_close()
    print('PASS official CLI API login/account-read, independent isolated homes, replace/disconnect; consented model probe, 401/429 and unexpected answer rejected; both billing modes verified on loopback')


if __name__=='__main__': test()