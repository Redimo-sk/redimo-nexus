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
import io
import errno
import ssl
import ctypes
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
        self.wfile.write(b'{"available":true,"transport":"https"}')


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
    lan.CONFIG=root/"lan.json"
    lan.CONFIG.write_text(json.dumps({"address":address,"clients":str(primary.network),"mode":"temporary"}))
    lan.RUN=root/"run"
    lan.RUN.mkdir(); os.chown(lan.RUN,65534,65534)
    lanclient=str(primary.network[2])
    laptop("ip","address","add",lanclient+"/32","dev","remote")
    laptop("ip","route","add","table","3118",address+"/32","via",uplink,"dev","remote","onlink")
    laptop("ip","rule","add","from",lanclient+"/32","table","3118")
    host("ip","route","add",lanclient+"/32","via",downlink,"dev","wire")

    def restrict_kernel():
        # Mirror a host refusing filter installation even on a TCP socket owned by the service.
        class Compare(ctypes.Structure):
            _fields_=[("arg",ctypes.c_uint),("op",ctypes.c_int),("a",ctypes.c_uint64),("b",ctypes.c_uint64)]
        lib=ctypes.CDLL("libseccomp.so.2")
        lib.seccomp_init.argtypes=[ctypes.c_uint32]
        lib.seccomp_init.restype=ctypes.c_void_p
        lib.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p]
        lib.seccomp_rule_add_array.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint,ctypes.POINTER(Compare)]
        lib.seccomp_load.argtypes=[ctypes.c_void_p]
        lib.seccomp_release.argtypes=[ctypes.c_void_p]
        ctx=lib.seccomp_init(0x7fff0000)
        assert ctx
        try:
            deny=0x50000|errno.EPERM
            assert lib.seccomp_rule_add_array(ctx,deny,lib.seccomp_syscall_resolve_name(b"bpf"),0,None)==0
            for opt in (26,50):
                constraints=(Compare*2)(Compare(1,4,socket.SOL_SOCKET,0),Compare(2,4,opt,0))
                assert lib.seccomp_rule_add_array(ctx,deny,lib.seccomp_syscall_resolve_name(b"setsockopt"),2,constraints)==0
            assert lib.seccomp_load(ctx)==0
        finally:
            lib.seccomp_release(ctx)
        with socket.socket() as sock:
            try: sock.setsockopt(socket.SOL_SOCKET,26,b"")
            except OSError as exc: assert exc.errno==errno.EPERM
            else: raise AssertionError("filter attachment unexpectedly permitted")
        credentials=dict(row.split(":",1) for row in Path("/proc/self/status").read_text().splitlines() if ":" in row)
        assert os.getuid()==65534 and int(credentials["CapEff"],16)==int(credentials["CapPrm"],16)==0
        assert int(credentials["NoNewPrivs"])==1

    @contextlib.contextmanager
    def service(fallback=False):
        ready_in,ready_out=os.pipe(); end_in,end_out=os.pipe()
        pid=os.fork()
        if pid==0:
            try:
                os.close(ready_in);os.close(end_out)
                os.setgroups([]);os.setgid(65534);os.setuid(65534)
                restrict_kernel()
                failure=(patch.object(vpn,"bind_device",side_effect=PermissionError()) if fallback
                         else contextlib.nullcontext())
                with failure, lan.listener(Application,enabled=True):
                    os.write(ready_out,b"1")
                    os.read(end_in,1)
                os._exit(0)
            except BaseException:
                import traceback
                traceback.print_exc()
                os._exit(1)
        os.close(ready_out);os.close(end_in)
        try:
            assert os.read(ready_in,1)==b"1"
            trust=root/"server.pem"
            pem=ssl.get_server_certificate((address,lan.PORT)).encode("ascii")
            assert lan.fingerprint(pem)==json.loads((lan.RUN/"public.json").read_bytes())["sha256"]
            trust.write_bytes(pem)
            with contextlib.redirect_stdout(io.StringIO()):
                if fallback:
                    try: setup.status()
                    except ValueError as exc: assert "VPN" in str(exc)
                    else: raise AssertionError("unavailable VPN reported healthy")
                else: setup.status()
            yield trust
        finally:
            os.close(ready_in);os.close(end_out)
            assert os.waitpid(pid,0)[1]==0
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
    with service() as trust:
        probe_tls(ns,trust,lanclient,True)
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
    laptop("ip","route","replace",address+"/32","dev","wgtest")
    host("ip","route","replace",client+"/32","dev","wgtest")
    with service(fallback=True) as trust:
        probe_tls(ns,trust,lanclient,True)
        probe_tls(ns,trust,client,False)
    with patch.object(sys,"argv",["lan_tls_setup.py","clear-vpn-peer"]):
        setup.main()
    with service() as trust:
        probe_tls((),trust,address,True)
        probe_tls(ns,trust,lanclient,True)
        probe_tls(ns,trust,client,False)
print("PASS UID 65534, zero capabilities, no_new_privs and filter attach EPERM; real WireGuard TLS, LAN and local status, wrong source/interface refused, fallback detected and revoke effective.")
