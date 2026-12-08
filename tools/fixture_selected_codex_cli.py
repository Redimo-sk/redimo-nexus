#!/usr/bin/python3 -I
"""QA receiver for a network-isolated test. No real OpenAI sign-in or credentials."""
import json
import os
from pathlib import Path
import sys

home=Path(os.environ["CODEX_HOME"])
qa=Path("/run/nexus-selected-test")
args=sys.argv[1:]
def emit(x):
    print(json.dumps(x),flush=True)
def audit(account,kind,prompt=None):
    with (qa/(account+".jsonl")).open("a") as out:
        print(json.dumps({"receiver":account,"kind":kind,"text":prompt,
              "profile":home.parent.name,"api_env":any(k in os.environ for k in ("OPENAI_API_KEY","CODEX_API_KEY"))}),file=out)
if "app-server" in args:
    for line in sys.stdin:
        req=json.loads(line);rid=req.get("id");method=req["method"]
        if method=="initialize":emit({"id":rid,"result":{}})
        elif method=="account/login/start":
            assert req["params"]=={"type":"chatgptDeviceCode"}
            # The QA owner sets the selected account separately from the dispatch request.
            account=(qa/(home.parent.name+".choice")).read_text()
            assert account in ("A","B")
            (home/"qa-account").write_text(account)
            (home/"auth.json").touch(mode=0o600)  # empty marker for the native adapter's permissions check
            audit(account,"login")
            emit({"id":rid,"result":{"type":"chatgptDeviceCode","userCode":"TEST-ONLY","loginId":"qa-login","verificationUrl":"https://auth.openai.com/codex/device"}})
            emit({"method":"account/login/completed","params":{"loginId":"qa-login","success":True}})
        elif method=="account/read":
            account=(home/"qa-account").read_text()
            emit({"id":rid,"result":{"account":{"type":"chatgpt","email":account+"@example.invalid","workspaceName":"QA"}}})
elif "exec" in args:
    assert 'forced_login_method="chatgpt"' in args and any('chatgpt.com/backend-api/codex' in arg for arg in args)
    assert not any('api.openai.com' in arg for arg in args) and "--model" not in args
    account=(home/"qa-account").read_text();prompt=sys.stdin.read()
    audit(account,"turn",prompt)
    if prompt=="uncertain":sys.exit(1)
    emit({"type":"item.completed","item":{"type":"agent_message","text":"QA-"+account+" "+prompt}})
    emit({"type":"turn.completed"})
else:sys.exit(2)
