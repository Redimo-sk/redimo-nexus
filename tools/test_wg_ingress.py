#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated kernel WireGuard and real TLS test. Run as root on disposable Ubuntu with ip and wg."""
import argparse
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"foundation"))
import lan_tls as lan
import lan_vpn_peer as vpn
import lan_tls_setup as setup
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler

# Allocate a synthetic primary address from the product's permitted LAN pool.
address = str(next(lan.PRIVATE[0].hosts()))
class Application(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_GET(self):
        self.send_response(200);self.end_headers()


parser=argparse.ArgumentParser()
parser.add_argument("--wg",default="/usr/bin/wg")
parser.add_argument("--inside",action="store_true")
args=parser.parse_args()
if not args.inside:
    os.execvp("unshare",["unshare","--net","--fork",sys.executable,__file__,"--inside","--wg",args.wg])
assert os.geteuid()==0
link = ipaddress.IPv4Network("192.0.2.0/24")  # RFC 5737 documentation network
uplink,downlink=map(str,(link[1],link[2]))
client,unapproved=map(str,(vpn.SHARED[1],vpn.SHARED[2]))
primary=ipaddress.ip_interface(address+"/24")
run=lambda *args,**kw:sp.run(args,check=True,stdout=sp.PIPE,**kw).stdout
probe="""import socket,ssl,sys
ctx=ssl.create_default_context(cafile=sys.argv[1])
try:
 with socket.create_connection((sys.argv[2],8443),1.2,(sys.argv[3],0)) as s:
  with ctx.wrap_socket(s,server_hostname=sys.argv[2]) as t:
   t.sendall(('GET /browser/status HTTP/1.1\\r\\nHost: '+sys.argv[2]+':8443\\r\\nConnection: close\\r\\n\\r\\n').encode())
   assert b'200' in t.recv(256).splitlines()[0]
except (TimeoutError,ConnectionError,ssl.SSLError):
 sys.exit(7)
"""
with tempfile.TemporaryDirectory() as folder,contextlib.ExitStack() as cleanup:
    root=Path(folder);lan.RUN=root
    vpn.POLICY=root/"peer.json"
    vpn.POLICY.write_text(json.dumps({"interface":"wgtest","client":client+"/32"}));vpn.POLICY.chmod(0o644)
    peer=sp.Popen(["unshare","--net","sleep","300"])
    cleanup.callback(lambda:(peer.terminate(),peer.wait(5)))
    for _ in range(80):
        if os.stat(f"/proc/{peer.pid}/ns/net").st_ino!=os.stat("/proc/self/ns/net").st_ino:break
        time.sleep(.025)
    else: raise RuntimeError("no second test namespace")
    ns=("nsenter","-t",str(peer.pid),"-n","--")
    def host(*cmd):return run(*cmd)
    def laptop(*cmd):return run(*ns,*cmd)
    host("ip","link","set","lo","up")
    host("ip","link","add","wire","type","veth","peer","name","remote")
    host("ip","link","set","remote","netns",str(peer.pid))
    for call,eth,under in [(host,"wire",uplink),(laptop,"remote",downlink)]:
        call("ip","addr","add",under+"/24","dev",eth)
        call("ip","link","set",eth,"up")
        call("ip","link","add","wgtest","type","wireguard")
    host("ip","addr","add",str(primary),"dev","lo")
    for addr in [client,unapproved]:
        laptop("ip","addr","add",addr+"/32","dev","wgtest")
    keys=[]
    for runner in [(),ns]:
        secret=run(args.wg,"genkey")
        keys.append(run(args.wg,"pubkey",input=secret).decode().strip())
        with os.fdopen(os.memfd_create("qa-wgkey"),"w+b") as key:
            key.write(secret);key.flush();key.seek(0)
            run(*runner,args.wg,"set","wgtest","private-key",f"/proc/self/fd/{key.fileno()}",
                "listen-port","51992",pass_fds=(key.fileno(),))
        del secret
    host(args.wg,"set","wgtest","peer",keys[1],"allowed-ips",client+"/32,"+unapproved+"/32")
    laptop(args.wg,"set","wgtest","peer",keys[0],"allowed-ips",address+"/32","endpoint",uplink+":51992")
    for runner in [host,laptop]:runner("ip","link","set","wgtest","up")
    for addr in [client,unapproved]:host("ip","route","add",addr+"/32","dev","wgtest")
    laptop("ip","route","add",address+"/32","dev","wgtest")
    def service():
        config={"address":address,"clients":str(primary.network),"mode":"temporary"}
        with lan.credentials(config) as (cert,key,_):
            trust=root/"server.pem";trust.write_bytes(Path(cert).read_bytes())
            web=lan.make_server(Application,config,cert,key)
        thread=threading.Thread(target=web.serve_forever);thread.start()
        return web,thread,trust
    def stop(web,thread):web.shutdown();thread.join();web.server_close()
    def probe_tls(prefix,trust,source,ok):
        result=sp.run([*prefix,sys.executable,"-c",probe,str(trust),address,source],timeout=5)
        assert result.returncode==(0 if ok else 7),(source,ok,result.returncode)
    # Verify the policy did not accidentally admit a prefix, a plain veth or a writable rule.
    original=vpn.POLICY.read_bytes()
    for data in [dict(interface="wire",client=client+"/32"),dict(interface="wgtest",client=str(vpn.SHARED))]:
        vpn.POLICY.write_text(json.dumps(data))
        try:vpn.read_peer(vpn.POLICY)
        except ValueError:pass
        else:raise AssertionError("invalid policy accepted")
    vpn.POLICY.write_bytes(original);vpn.POLICY.chmod(0o666)
    try:vpn.read_peer(vpn.POLICY)
    except ValueError:pass
    else:raise AssertionError("writable policy accepted")
    vpn.POLICY.chmod(0o644)
    # The actual service user has no network administration capabilities.
    with patch.object(sys,"argv",["lan_tls_setup.py","vpn-peer","wgtest",client+"/32"]):
        setup.main()
    root.chmod(0o755)
    run("setpriv","--reuid=nobody","--regid=nogroup","--clear-groups","--no-new-privs",
        sys.executable,"-B","-c",
        "import pathlib,socket,sys;sys.path.insert(0,sys.argv[1]);import lan_vpn_peer as v;"
        "v.POLICY=pathlib.Path(sys.argv[2]);s=socket.socket();assert str(v.install(s))==sys.argv[3]",
        str(Path(__file__).resolve().parents[1]/"foundation"),str(vpn.POLICY),client)
    web,thread,trust=service()
    try:
        assert web.vpn_peer==vpn.SHARED[1]
        probe_tls((),trust,address,True)
        probe_tls(ns,trust,client,True)
        probe_tls(ns,trust,unapproved,False)
        # Route the very same assigned test address via the other interface. Both directions
        # are valid, so the control TCP listener proves that ordinary routing would allow it.
        laptop("ip","route","replace",address+"/32","via",uplink,"dev","remote")
        host("ip","route","replace",client+"/32","via",downlink,"dev","wire")
        with socket.socket() as control:
            control.bind((address,0));control.listen()
            run(*ns,sys.executable,"-c","import socket,sys;socket.create_connection((sys.argv[1],int(sys.argv[2])),2,(sys.argv[3],0)).close()",
                address,str(control.getsockname()[1]),client)
        probe_tls(ns,trust,client,False)
    finally:stop(web,thread)
    laptop("ip","route","replace",address+"/32","dev","wgtest")
    host("ip","route","replace",client+"/32","dev","wgtest")
    with patch.object(sys,"argv",["lan_tls_setup.py","clear-vpn-peer"]):
        setup.main()
    web,thread,trust=service()
    try:
        assert web.vpn_peer is None
        probe_tls((),trust,address,True);probe_tls(ns,trust,client,False)
    finally:stop(web,thread)
print("PASS real WireGuard handshake and TLS, primary LAN retained, one peer, wrong client and wrong ingress refused, rollback restored LAN-only operation.")
