# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
import http.client,json,os,pwd,socket,subprocess,tempfile,time
from pathlib import Path
def verify_browser(env, mid, thread, task, cid, project, safe_text, collect):
    """Use only the synthetic unnetworked MariaDB scenario's personal owner entry."""
    assert Path('/proc/self/ns/net').stat().st_ino != Path('/proc/1/ns/net').stat().st_ino
    chrome=Path(os.environ['NEXUS_TEST_CHROME']).resolve(strict=True)
    driver=Path(os.environ['NEXUS_TEST_CHROMEDRIVER']).resolve(strict=True)
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1',0))
        port=reserve.getsockname()[1]
    def request(method,path,payload=None):
        with_connection=http.client.HTTPConnection('127.0.0.1',port,timeout=45)
        try:
            with_connection.request(method,path,json.dumps(payload) if payload is not None else None,{'Content-Type':'application/json'})
            response=with_connection.getresponse()
            body=json.loads(response.read())['value']
            if response.status>=400:
                raise RuntimeError('webdriver error '+str(body.get('error')))
            return body
        finally:with_connection.close()
    with tempfile.TemporaryDirectory(dir='/dev/shm') as home:
        a=pwd.getpwnam('nobody')
        os.chown(home,a.pw_uid,a.pw_gid)
        en=dict(env,LD_LIBRARY_PATH=os.environ.get("NEXUS_TEST_CHROME_LIBS",""),HOME=home,XDG_RUNTIME_DIR=home,TMPDIR=home)
        proc=subprocess.Popen([driver,'--port='+str(port),'--log-level=OFF'],env=en,user=a.pw_uid,group=a.pw_gid,extra_groups=[],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        session=None
        holder=None
        try:
            until=time.monotonic()+10
            while time.monotonic()<until:
                try:request('GET','/status');break
                except OSError:time.sleep(.1)
            session=request('POST','/session',{'capabilities':{'alwaysMatch':{'goog:chromeOptions':{'binary':str(chrome),'args':['--headless=new','--no-sandbox','--disable-dev-shm-usage','--disable-background-networking','--disable-gpu','--window-size=1280,900','--user-data-dir='+home+'/profile']}}}})
            sid='/session/'+session['sessionId']
            def execute(script,args=[]):
                return request('POST',sid+'/execute/sync',{'script':script,'args':args})
            getter="import socket,sys;s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);s.sendall(b'SESSION\\n');sys.stdout.buffer.write(s.makefile('rb').readline())"
            holder=subprocess.Popen(['runuser','-u','nobody','--','python3','-u','-c',getter+';sys.stdin.buffer.read(1)',env['NEXUS_TEST_OWNER_SOCKET']],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
            ticket=holder.stdout.readline().decode().strip()
            assert len(ticket)==43
            request('POST',sid+'/url',{'url':'http://127.0.0.1:'+env['NEXUS_TEST_OWNER_PORT']+'/#ticket='+ticket})
            assert execute("const b=document.querySelector('#public-risk-next');if(!b || b.disabled)return false;b.click();return true;")
            selector=f'.first-transcript [data-event-id="m{mid}"]'
            def until(script, *args):
                deadline=time.monotonic()+15
                while time.monotonic()<deadline:
                    # The first conversation repaints after loading its current goal.
                    execute("const b=document.querySelector(arguments[0]+' details.nx-team-review');if(b && !b.open)b.querySelector('summary').click()",[selector])
                    if execute(script,[selector,*args]):return
                    time.sleep(.1)
                state=execute("const d=document.querySelector(arguments[0]+' details');return [!!d,d?.open,d?.innerText]",[selector])
                raise AssertionError(("synthetic owner UI condition",script[:90],state))

            open_detail="""const box=document.querySelector(arguments[0]+' details.nx-team-review');
              if(!box)return false;if(!box.open)box.querySelector('summary').click();return box.open;"""
            click="""const b=[...document.querySelectorAll(arguments[0]+' details button')].find(
                el=>el.textContent.trim()===arguments[1] && el.getClientRects().length && !el.disabled);
                if(!b)return false;b.click();return true;"""
            appears="""const box=document.querySelector(arguments[0]+' details[open]');return !!box &&
                [...box.querySelectorAll('p')].some(el=>el.textContent===arguments[1] && el.getClientRects().length);"""
            until(open_detail)
            until(click,"Skontrolovať text pre Claude")
            until("""const box=document.querySelector(arguments[0]+' details[open]');
                const pre=box?.querySelector('pre');const values=[...(box?.querySelectorAll('bdi')||[])].map(e=>e.textContent);
                return pre?.textContent===arguments[1] && pre.childElementCount===0 &&
                arguments[2].every(value=>values.includes(value));""",
                safe_text,[str(project),str(task),cid,"fixture-policy-1"])
            until(click,"Sprístupniť tento text pre Claude")
            until(appears,"Text je schválený na prevzatie.")
            collect(safe_text)
            request('POST',sid+'/refresh',{})
            until(open_detail)
            until(appears,"Claude prevzal schválený text.")
            print("PASS Chrome", session["capabilities"]["browserVersion"], "real owner preview, approval, MCP pickup, "
                  "refreshed receipt; synthetic thread/message/task",thread,mid,task,flush=True)
        finally:
            if session:
                try:request('DELETE','/session/'+session['sessionId'])
                except OSError:pass
            if holder:
                holder.stdin.close();holder.wait(8)
            proc.terminate();proc.wait(8)
