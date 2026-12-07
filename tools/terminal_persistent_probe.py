# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Assertions for a real isolated Chrome/Cockpit test with disposable Ubuntu users."""
import re
import time


def eventually(check, reason, seconds=25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(.1)
    raise AssertionError(reason)


def exercise(browser, guest, marker, pids, type_shell, submit, password, other_token, base, trace):
    js = browser.js
    call = browser.call
    home = guest / "home/qa-cockpit"
    result = home / marker
    trigger = home / (marker + "-continue")
    finished = home / (marker + "-finished")
    auth_request = """const [path,method,token,data]=arguments;
        const opts={method,headers:{'X-Nexus-Key':token || sessionStorage.access}};
        if(data!==null){opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(data)}
        return fetch(path,opts).then(async r=>({code:r.status,body:await r.json()}))"""

    def status(token=None):
        data = js(auth_request, "/terminal/status", "GET", token, None)
        assert data["code"] == 200 and data["body"]["available"]
        return data["body"]["workspace"]

    def snapshot():
        state = status()
        return ([(w["id"], w["purpose"], w["title"]) for w in state["windows"]],
                state["active"], state["visible"])

    def shell_panel():
        browser.wait("document.querySelectorAll('#nx-terminal [role=tab]').length===2")
        if js("return document.querySelector('#nx-terminal').inert"):
            js("document.querySelector('.nx-terminal-tab').click()")
        browser.wait("!document.querySelector('#nx-terminal').inert")

    def enter(i):
        js("document.querySelectorAll('#nx-terminal [role=tab]')[arguments[0]].click()",i)
        browser.wait("document.querySelector('#nx-terminal [role=tabpanel]:not([inert]) iframe')!==null")
        frame = js("return document.querySelector('#nx-terminal [role=tabpanel]:not([inert]) iframe')")
        call("WebDriver:SwitchToFrame",{"id":frame})
        browser.wait("document.querySelector('textarea.xterm-helper-textarea') || document.querySelector('#login-user-input')?.getClientRects().length")
        challenged=js("return !!document.querySelector('#login-user-input')?.getClientRects().length")
        if challenged:
            js(submit, "qa-cockpit", password)
        browser.wait("document.querySelector('textarea.xterm-helper-textarea')")
        time.sleep(.3)
        return challenged

    def parent():
        call("WebDriver:SwitchToFrame", {"id":None})

    def start_time(pid):
        return (guest/"proc"/str(pid)/"stat").read_text().rsplit(")",1)[1].split()[19]
    starts={pid:start_time(pid) for pid in pids}

    def prove_pid(i, require_pam=False):
        challenged=enter(i)
        if require_pam: assert challenged, "reauthenticated owner skipped the required new PAM step"
        result.unlink(missing_ok=True)
        type_shell(f"echo $$:$PWD:$QA_NEXUS > ~/{marker}")
        eventually(lambda: result.exists() and result.stat().st_size, "no reply from restored PTY")
        actual, cwd, var = result.read_text().strip().split(":",2)
        assert int(actual)==pids[i] and start_time(pids[i])==starts[pids[i]]
        if i==0: assert (cwd,var)==("/tmp","retained")
        result.unlink()
        parent()

    eventually(lambda: len(status()["windows"])==2 and snapshot()[0][-1][2]=="Kontrola servera",
               "renamed window absent from persistent status")
    windows, active, visible = snapshot()
    assert visible and all(re.fullmatch(r"[a-f0-9]{32}",w[0]) for w in windows)
    assert len({w[0] for w in windows}) == 2 and active==windows[1][0]
    assert not status(other_token)["windows"]
    denial=js(auth_request,"/terminal/open","POST",other_token,{"workspace":active})
    assert denial == {"code":409,"body":{"error":"unknown_window"}}
    assert not status(other_token)["windows"]
    browser.request("POST","/refresh",{})
    shell_panel()
    assert js("return document.querySelector('#nx-terminal [aria-selected=true]').title")=="Kontrola servera"
    assert snapshot()==(windows,active,visible)
    prove_pid(0)
    prove_pid(1)
    enter(1)
    type_shell(f"(while [ ! -e ~/{trigger.name} ]; do sleep 0.2; done; printf done > ~/{finished.name}) &")
    old_terminal_url=js("return location.origin+location.pathname")
    parent()
    logout=js(auth_request,"/browser/logout","POST",None,{})
    assert logout["code"]==200
    assert js(auth_request,"/terminal/status","GET",None,None)["code"]==403
    def transports_closed():
        rows=trace.read_text().splitlines()
        return rows.count("WS accepted")>=2 and rows.count("WS requested")==rows.count("WS ended")
    eventually(transports_closed,"authenticated old sockets survived logout")
    trigger.touch()
    eventually(lambda: finished.exists() and finished.read_bytes()==b"done","detached command did not finish")
    assert all((guest/"proc"/str(pid)).is_dir() for pid in pids)
    call("WebDriver:SwitchToFrame",{"id":1})
    js("location.replace(arguments[0])",old_terminal_url)
    browser.wait("document.body.innerText.trim()==='{}'")
    parent()
    # Synthetic Nexus identity issuance is scoped to this namespace. The original
    # access cannot be reused after logout. Neither session value leaves the page.
    assert js("""return fetch('/qa-renew',{method:'POST',headers:{'X-QA-Identity':arguments[0]}})
      .then(async r=>{if(!r.ok)return false;const prev=sessionStorage.access;
        sessionStorage.access=(await r.json()).session;return prev!==sessionStorage.access})""",password)
    call("WebDriver:Navigate",{"url":base+"/"})
    shell_panel()
    assert snapshot()==(windows,active,visible)
    assert js("return document.querySelector('#nx-terminal [aria-selected=true]').title")=="Kontrola servera"
    prove_pid(0, require_pam=True)
    prove_pid(1)
    js("document.querySelector('.nx-terminal-toolbar button[aria-label=\"Ukončiť vybrané okno terminálu\"]').click()")
    eventually(lambda: not (guest/"proc"/str(pids[1])).exists(), "closed PTY is alive")
    assert (guest/"proc"/str(pids[0])).exists()
    assert [w["id"] for w in status()["windows"]]==[windows[0][0]]
    prove_pid(0)
    js("document.querySelector('.nx-terminal-toolbar button[aria-label=\"Ukončiť vybrané okno terminálu\"]').click()")
    eventually(lambda: not (guest/"proc"/str(pids[0])).exists() and not status()["windows"], "last shell survived close")
    for path in (trigger,finished,result): path.unlink(missing_ok=True)
    print("PASS real browser and two Cockpit PTYs: same PIDs across refresh and renewed Nexus session; detached work completed, active title restored, foreign UID denied, original transport rejected, individual close ended only its shell.")
