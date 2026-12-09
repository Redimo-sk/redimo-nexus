#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Isolated QA: real OpenBao KV v2, one Linux uid, two synthetic native sessions.
Run inside a fresh Linux mount and net namespace. The operator fixture never touches any actual login.
"""
import argparse, contextlib, ctypes, hashlib, io, json, os, pathlib, pwd, secrets, shutil
import signal, socket, subprocess as sp, sys, tempfile, time, urllib.error, urllib.request, uuid
from unittest.mock import patch
P=pathlib.Path
sys.path.insert(0,str(P(__file__).resolve().parents[1]/'foundation'))
import claude_connection as seats, claude_manager as cm, claude_manager_scope as scope, bridge_provider_start as bridge
BAO_SHA='3bc86bbae4adaa1c79bb84670a09d4add3a4a4533d8f7eae95e23127a64a6ff8'
def same(a,b):
    if a!=b: raise RuntimeError('unexpected QA result')
def check(v):
    if not v: raise RuntimeError('QA assertion failed')
def run(*a):sp.run(a,check=True,stdout=sp.DEVNULL,stderr=sp.PIPE)

def run_fixture(bin_path):
    same(os.getuid(),0)
    for n in ('net','mnt'): check(os.stat('/proc/self/ns/'+n).st_ino!=os.stat('/proc/1/ns/'+n).st_ino)
    run('ip','link','set','lo','up')
    uid=58117
    try:pwd.getpwuid(uid)
    except KeyError:pass
    else: raise RuntimeError('QA UID already exists')
    op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with tempfile.TemporaryDirectory(prefix='nx-vault-fixture-',dir='/run') as rd, tempfile.TemporaryDirectory(prefix='nx-claude-home-',dir='/tmp') as hd:
        root=P(rd);root.chmod(0o711);home=P(hd)
        os.chown(home,uid,uid);home.chmod(0o700)
        bao=root/'bao';shutil.copyfile(bin_path,bao)
        check(hashlib.sha256(bao.read_bytes()).hexdigest()==BAO_SHA);bao.chmod(0o755)
        storage=root/'storage';storage.mkdir();os.chown(storage,65534,65534);storage.chmod(0o700)
        config=root/'server.hcl';config.write_text('storage "raft" { node_id="qa"\n path = "'+str(storage)+'" }\nlistener "tcp" { address="127.0.0.1:18237" tls_disable=true }\napi_addr="http://127.0.0.1:18237"\ncluster_addr="https://127.0.0.1:18238"\n');config.chmod(0o644)
        url='http://127.0.0.1:18237/v1/';proc=None;token=None; mounts=[]
        def req(verb,path,data=None,auth=None):
            h={'Content-Type':'application/json'}
            if auth: h['X-Vault-Token']=auth
            with op.open(urllib.request.Request(url+path,None if data is None else json.dumps(data).encode(),headers=h,method=verb),timeout=35) as resp:
                b=resp.read(131072);return json.loads(b) if b else {}
        def start():
            nonlocal proc
            proc=sp.Popen([str(bao),'server','-config='+str(config)],cwd='/',env={'PATH':'/usr/bin:/bin','HOME':'/nonexistent'},user=65534,group=65534,extra_groups=(),stdout=sp.DEVNULL,stderr=sp.DEVNULL)
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError('isolated OpenBao startup')
                try:req('GET','sys/init');return
                except (OSError,ValueError):time.sleep(.1)
            raise RuntimeError('isolated OpenBao timeout')
        def stop():
            if proc and proc.poll() is None:proc.terminate();proc.wait(timeout=12)
        try:
            start();init=req('PUT','sys/init',{'secret_shares':1,'secret_threshold':1})
            key=init['keys'][0] if 'keys' in init else init['keys_base64'][0];token=init['root_token'];del init
            same(req('PUT','sys/unseal',{'key':key})['sealed'],False)
            req('POST','sys/mounts/qa',{'type':'kv','options':{'version':'2'}},token)
            ids=sorted(str(uuid.uuid4()) for _ in range(2));expected={}
            for i,cid in enumerate(ids):
                native={'loggedIn':True,'authMethod':'claude.ai','apiProvider':'firstParty','subscriptionType':'pro','orgId':None,'email':f'qa-{i}@example.invalid'}
                # These non-provider random markers cannot authenticate anywhere.
                item={'marker':secrets.token_hex(18),'account_pin':scope.account_pin(native)}
                same(req('POST','qa/data/claude/subscription/'+cid,{'options':{'cas':0},'data':item},token)['data']['version'],1)
                expected[cid]=item
            stop();start();same(req('GET','sys/seal-status')['sealed'],True)
            same(req('PUT','sys/unseal',{'key':key})['sealed'],False)
            seats.ROOT=root/'views';seats.POLICY=root/'policies';seats.ROOT.mkdir(mode=0o755);seats.POLICY.mkdir(mode=0o755)
            labels=dict(zip(ids,['QA A','QA B']));policy=seats.POLICY/(str(uid)+'.json')
            good={cid:{'label':labels[cid],'account_pin':expected[cid]['account_pin']} for cid in ids}
            policy.write_text(json.dumps(dict(good,**{ids[1]:dict(good[ids[1]],account_pin=expected[ids[0]]['account_pin'])})))
            try:seats.roster(uid)
            except seats.Unavailable:pass
            else:raise RuntimeError('duplicate identity accepted')
            policy.write_text(json.dumps(good))
            holder=seats.ROOT/str(uid);holder.mkdir(mode=0o755)
            for cid in ids:
                # Clipped accounts each get a different reader policy; prove B cannot read A.
                scope_name='qa-'+cid
                acl='path "qa/data/claude/subscription/'+cid+'" { capabilities=["read"] }\npath "qa/metadata/claude/subscription/'+cid+'" { capabilities=["read"] }'
                req('PUT','sys/policies/acl/'+scope_name,{'policy':acl},token)
                auth=req('POST','auth/token/create',{'policies':[scope_name],'no_default_policy':True,'ttl':'2m'},token)['auth']['client_token']
                item=req('GET','qa/data/claude/subscription/'+cid,auth=auth)['data']['data'];same(item,expected[cid])
                other=ids[1] if cid==ids[0] else ids[0]
                try:req('GET','qa/data/claude/subscription/'+other,auth=auth)
                except urllib.error.HTTPError as e:same(e.code,403)
                else:raise RuntimeError('cross-account read')
                meta=req('GET','qa/metadata/claude/subscription/'+cid,auth=auth)['data'];same(meta['current_version'],1)
                # Isolated owner adapter fixture. Only the two synthetic markers ever enter these tmpfs views.
                directory=holder/cid;directory.mkdir(mode=0o755);mp=directory/'config';mp.mkdir(mode=0)
                run('mount','-t','tmpfs','-o',f'mode=0700,uid={uid},gid={uid},size=4m,nosuid,nodev,noexec','none',str(mp));mounts.append(mp)
                marker=mp/'qa-marker';marker.write_text(item['marker']);os.chown(marker,uid,uid);marker.chmod(0o600)
                fd=os.open(mp,os.O_PATH|os.O_DIRECTORY)
                try:mid=int(next(l.split()[1] for l in P(f'/proc/self/fdinfo/{fd}').read_text().splitlines() if l.startswith('mnt_id:')))
                finally:os.close(fd)
                (directory/'lease.json').write_text(json.dumps(dict(v=1,connection=cid,uid=uid,label=labels[cid],vault_ref='claude/subscription/'+cid,vault_version=1,mount_id=mid,expires=int(time.time())+230,account_pin=item['account_pin'])))
                (mp/'qa-status.json').write_text(json.dumps({'loggedIn': True, 'authMethod':'claude.ai','apiProvider':'firstParty','subscriptionType':'pro','orgId':None,'email':f'qa-{ids.index(cid)}@example.invalid'}))
            shim=root/'native-qa'
            shim.write_text("""#!/usr/bin/python3
import os, sys
from pathlib import Path
cfg=Path(os.environ['CLAUDE_CONFIG_DIR'])
if sys.argv[1:]==['auth','status']:
    print((cfg/'qa-status.json').read_text())
else:
    if '--session-id' in sys.argv:
        session=sys.argv[sys.argv.index('--session-id')+1]
        folder=cfg/'projects'/'qa-native'
        folder.mkdir(parents=True,exist_ok=True)
        (folder/(session+'.jsonl')).write_text('{}')
    data=sys.stdin.buffer.read()
    with (Path.cwd()/'qa-received').open('ab') as out: out.write(data)
""")
            shim.chmod(0o755)
            # The parent controls only synthetic infrastructure. All product operations below run as the SAME non-root user.
            parent,child=socket.socketpair();pid=os.fork()
            if pid==0:
                try:
                    parent.close();os.setgroups([]);os.setgid(uid);os.setuid(uid);cm._home=lambda:home
                    os.environ['ANTHROPIC_API_KEY']='synthetic-should-be-absent'
                    with patch('builtins.input',return_value='2'):same(seats.choose(),ids[1])
                    profiles={c:cm.Profile(c).prepare() for c in ids}
                    records={c:seats.lease(c,stored=True) for c in ids};locks=[]
                    for c,p in profiles.items():
                        lock=cm._single(p);check(lock is not None);locks.append(lock);same(cm._single(cm.Profile(c)),None)
                        same((p.config/'qa-marker').read_text(),expected[c]['marker'])
                        check('ANTHROPIC_API_KEY' not in p.environment());check(p.config==P(p.environment()['CLAUDE_CONFIG_DIR']))
                    a,b=ids;pa,pb=profiles[a],profiles[b]
                    hist={c:cm.bind(p,None)['session'] for c,p in profiles.items()};check(hist[a]!=hist[b]);same(cm.thread(pb)['exists'],True)
                    for fd in locks:os.close(fd)
                    cm.claude_native.BINARY=shim
                    cm.claude_native.installed=lambda:True
                    cm.reporting=lambda:False
                    check(all(cm._sign_in(profiles[c])[0]=='ready' for c in ids))
                    report_a=pa.config/'qa-status.json'
                    original=report_a.read_bytes();report_a.unlink();report_a.write_bytes((pb.config/'qa-status.json').read_bytes())
                    same(cm._sign_in(pa)[0],'unverified');same(cm._sign_in(pb)[0],'ready')
                    report_a.write_bytes(original);same(cm._sign_in(pa)[0],'ready')
                    with patch('os.isatty',return_value=True),patch.object(seats,'roster',return_value=None):
                        same(cm.main(['connect']),1)
                    payload=b'PUBLIC-QA-MESSAGE'
                    def count(p):
                        f=p.work/'qa-received'
                        return f.stat().st_size if f.exists() else 0
                    def send(c):
                        r,w=os.pipe();os.write(w,payload);os.close(w);runner=os.fork()
                        if runner==0:
                            os.dup2(r,0);os.close(r)
                            with patch('os.isatty',return_value=True):
                                os._exit(cm.main(['--connection',c,'open']))
                        os.close(r);return os.waitstatus_to_exitcode(os.waitpid(runner,0)[1])
                    same(send(a),0);same(send(b),0)
                    same([count(pa),count(pb)],[len(payload)]*2)
                    with patch.object(bridge.subprocess,'Popen',side_effect=AssertionError('unexpected provider')) as guard:
                        same(bridge.main(a),bridge.UNAVAILABLE);same(bridge.main(b),bridge.UNAVAILABLE);same(bridge.main(),bridge.UNAVAILABLE)
                        same(guard.call_count,0)
                    with patch('os.isatty',return_value=True), patch('builtins.input',return_value='odpojiť 1'):
                        same(cm.main(['connect']),0)
                    before=count(pa),count(pb);check(send(a)!=0)
                    after=count(pa),count(pb);delta1=tuple(x-y for x,y in zip(after,before));same(delta1,(0,0))
                    same(cm.disconnected(pb),False)
                    check(cm._started(pb,hist[b]) and cm._started(pa,hist[a]))
                    check(not cm._started(pb,hist[a]) and not cm._started(pa,hist[b]))
                    same(send(b),0)
                    same(count(pb),before[1]+len(payload));same(cm.bind(pb,None)['session'],hist[b])
                    child.sendall(b'D');same(child.recv(1),b'R')
                    with patch('builtins.input',return_value='1'):
                        try:seats.choose()
                        except seats.Unavailable:pass
                        else:raise RuntimeError('offline selection accepted')
                    before=count(pa),count(pb);check(send(a)!=0)
                    after=count(pa),count(pb);delta2=tuple(x-y for x,y in zip(after,before));same(delta2,(0,0))
                    same(send(b),0);B_explicit=count(pb)-before[1];same(B_explicit,len(payload))
                    with patch.object(bridge.subprocess,'Popen',side_effect=AssertionError('unexpected provider')) as guard:
                        same(bridge.main(a),bridge.UNAVAILABLE);same(guard.call_count,0)
                    metrics=dict(after_disconnect_A_bytes=delta1[0],after_disconnect_B_bytes=delta1[1],
                        after_vault_loss_A_bytes=delta2[0],after_vault_loss_B_bytes=delta2[1],
                        separately_selected_B_bytes=B_explicit,offline_bridge_processes=guard.call_count)
                    child.sendall(json.dumps(metrics).encode());child.close();os._exit(0)
                except BaseException as e:
                    # No data or credentials in failures.
                    import traceback
                    print('child_failure',type(e).__name__,[(x.name,x.lineno) for x in traceback.extract_tb(e.__traceback__)[-4:]],file=sys.stderr,flush=True)
                    os._exit(3)
            child.close();parent.settimeout(45)
            try:
                same(parent.recv(1),b'D')
                (holder/ids[0]/'lease.json').unlink();parent.sendall(b'R');metrics=json.load(parent.makefile('r'))
            finally:
                parent.close();_,status=os.waitpid(pid,0);same(os.waitstatus_to_exitcode(status),0)
            return dict(openbao_version='2.7.3',kv_v2_persisted_after_restart=2,cross_account_forbidden=2,uid_count=1,
                        simultaneously_locked_profiles=2,separate_transcript_ids=2,**metrics,
                        duplicate_enrollment_rejected=True,native_pin_mismatch_rejected=True,unenrolled_browser_connect_rejected=True,personal_accounts_used=0,real_provider_requests=0,production_writes=0)
        finally:
            stop()
            for mp in reversed(mounts):run('umount',str(mp))

if __name__=='__main__':
    args=argparse.ArgumentParser();args.add_argument('bao',type=P)
    print(json.dumps(run_fixture(args.parse_args().bao)))
