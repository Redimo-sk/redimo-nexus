# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run only via test-mistral-k9-offline.sh. Real worker and adapter, mock TLS provider."""
import concurrent.futures, http.server, json, os, shutil, socket, ssl, sys, threading, uuid
from pathlib import Path
from unittest.mock import patch
assert {i[1] for i in socket.if_nameindex()} == {"lo"}
foundation=Path(__file__).resolve().parents[1]/"foundation"
sys.path.insert(0,str(foundation))
import k9_runtime as runtime
import k9_broker as broker

def ident(): return str(uuid.uuid4())
accounts=[ident(),ident()]
connections=[ident(),ident()]
keys=[ident(),ident()]
method="mistral_vault_api"
waiting,release=threading.Event(),threading.Event()
seen=[]
class Server(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        assert self.path=="/v1/chat/completions" and self.headers["Host"]=="api.mistral.ai"
        key=self.headers.get("Authorization","").removeprefix("Bearer ")
        idx=keys.index(key)
        req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert req["model"]==("model-a","model-b")[idx] and req["stream"] is False
        msg=req["messages"]
        assert len(msg)==1 and msg[0]["role"]=="user" and set(msg[0])=={"role","content"}
        prompt=msg[0]["content"]; seen.append((idx,prompt))
        if prompt=="wait":
            waiting.set(); release.wait(timeout=12)
        status={"quota":429,"auth":401,"missing":404,"redirect":307}.get(prompt,200)
        value="OK" if prompt==runtime.PROBE_PROMPT else ("A","B")[idx]
        assert req["max_tokens"]==(16 if prompt==runtime.PROBE_PROMPT else 4096)
        body=json.dumps({"choices":[{"index":0,"finish_reason":"length" if prompt=="partial" else "stop",
                   "message":{"role":"assistant","content":key if prompt=="echo" else value}}]}).encode()
        self.send_response(status);self.send_header("Content-Length",str(len(body)));self.end_headers()
        try:self.wfile.write(body)
        except OSError:pass

def main():
    tmp=Path(sys.argv[1]); server=http.server.ThreadingHTTPServer(("127.0.0.1",443),Server)
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.load_cert_chain(tmp/"server.crt",tmp/"server.key")
    server.socket=ctx.wrap_socket(server.socket,server_side=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    adapters=tmp/"adapters"; adapters.mkdir(mode=0o700)
    path=adapters/method;shutil.copyfile(foundation/("k9-adapter-"+method+".py"),path);path.chmod(0o755)
    worker=runtime.Worker("mistral",table={method:{"provider":"mistral","env":"MISTRAL_API_KEY"}},
                          adapters=adapters, trusted_uid=os.getuid(), broker_uid=os.getuid(), run=tmp)
    worker.workdir.mkdir(mode=0o700)
    ticket=ident()
    probe={"action":"probe","account_id":accounts[0],"ticket":ticket,"model":"model-a"}
    wrong_leaf="lease:v1:"+worker.principal+":mistral:"+method+":"+accounts[1]
    with patch.object(runtime.wire,"rpc",side_effect=[{"ref":wrong_leaf},{}]), \
            patch.object(runtime.local_vault,"read_lease",side_effect=AssertionError("foreign leaf was read")):
        try: worker.handle(os.getuid(),probe)
        except runtime.wire.Refused as exc: assert exc.code=="unavailable"
        else: raise AssertionError("foreign lease accepted")
    # Real broker admission on controlled rows. This does not pretend to test a live DB.
    class Rows:
        def __init__(self,current):
            self.rows=iter([dict(account_id=accounts[0],binding_state="active",connection_generation=1,
                      is_current=current,is_active=1,access_mode="api",access_method=method,
                      provider_key="mistral",account_generation=1),
                      dict(account_id=accounts[0],state="ready",access_method=method,provider="mistral",
                           generation=1)])
        def execute(self,*args): pass
        def fetchone(self): return next(self.rows)
    from types import SimpleNamespace
    gate=SimpleNamespace(methods=worker.methods,unreconciled=set())
    assert broker.Broker.admit(gate,Rows(1),connections[0],1)["state"]=="ready"
    for current,gen in [(0,1),(1,2)]:
        try: broker.Broker.admit(gate,Rows(current),connections[0],gen)
        except runtime.wire.Refused as exc: assert exc.code=="conflict"
        else: raise AssertionError("superseded connection accepted")
    def run(i,prompt,action="work",model=None):
        return worker.run(accounts[i],method,action,("model-a","model-b")[i] if model is None else model,
                          prompt,connections[i] if action=="work" else "",keys[i])
    try:
        assert all(run(i,runtime.PROBE_PROMPT,"probe")=={"text":"OK"} for i in range(2))
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            a=pool.submit(run,0,"wait")
            assert waiting.wait(8)
            assert pool.submit(run,1,"other").result(8)=={"text":"B"}
            worker.stop(accounts[0]); assert "error" in a.result(8)
            release.set()
        assert run(1,"still-active")=={"text":"B"}
        for p,code in (("quota","provider_failed"),("auth","provider_rejected_key"),("missing","model_unavailable"),
                       ("redirect","provider_failed"),("partial","provider_invalid_output"),("echo","provider_invalid_output")):
            assert run(1,p)=={"error":code},p
        before=len(seen); assert run(1,"absent-model",model="")=={"error":"model_unavailable"}
        assert len(seen)==before==11,seen
        assert not list(worker.workdir.iterdir()) and not worker.groups
        print("PASS 2 probes, distinct accounts/models, simultaneous A/B, stop A, B reply, 6 failure cases, blank model blocked.")
        print("PASS foreign lease rejected before vault read, stale generation and superseded connection refused by broker admission.")
        print("11 HTTPS POSTs on isolated loopback. 0 external requests. No persisted worker request files.")
    finally:
        release.set(); server.shutdown(); server.server_close()

if __name__=="__main__":main()
