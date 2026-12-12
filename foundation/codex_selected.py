# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Subscription-only Codex transport for an already authorized Nexus connection.

The integrator supplies the trusted binding from enrollment/review. Never construct it
from the request body alone. This module has no HTTP surface or default account.
A fresh, private tmpfs home lasts only for this process and this enrollment generation.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import re
import hmac
import json
import os
import stat
import secrets
import tempfile
import threading
import time
from uuid import UUID

import codex_adapter as native


class Unavailable(RuntimeError):
    def __init__(self):
        super().__init__("selected_codex_connection_unavailable")


@dataclass(frozen=True)
class Binding:
    connection: str
    generation: str
    owner: int
    account: int
    mode: str
    method: str

    def __post_init__(self):
        for v in (self.connection, self.generation):
            if type(v) is not str or str(UUID(v)) != v or UUID(v).int == 0:
                raise ValueError("invalid_codex_binding")
        if (type(self.owner) is not int or self.owner < 1 or type(self.account) is not int
                or self.account < 1 or (self.mode,self.method) != ("subscription","chatgpt_device")):
            raise ValueError("invalid_codex_binding")


class _Profile:
    def __init__(self, binding):
        parent=native.ROOT.parent
        native._check_runtime(parent)
        info=parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0,os.geteuid()) or info.st_mode & 0o022:
            raise Unavailable()
        self.directory = tempfile.TemporaryDirectory(prefix="selected-codex-",dir=native.ROOT.parent)
        self.root = Path(self.directory.name)
        self.binding = binding
        self.lock = threading.RLock()
        self.state = "new"
        self.rpc = None
        self._salt=secrets.token_bytes(32)
        self._pin=None

    def drop_rpc(self):
        if self.rpc is not None:
            native._close_server(self.rpc)
            self.rpc = None

    def start(self):
        # A second login (even to the same account) requires a fresh approved generation.
        if self.state != "new":
            raise Unavailable()
        try:
            self.rpc = native._start_server(self.root,"chatgpt")
            r = self.rpc.send("account/login/start",{"type":"chatgptDeviceCode"},2)
            v, code, ident = r.get("verificationUrl"), r.get("userCode"), r.get("loginId")
            if (r.get("type")!="chatgptDeviceCode" or v!=native.VERIFY_URL or
                    type(code) is not str or not re.fullmatch(r"[A-Za-z0-9-]{4,24}",code)
                    or type(ident) is not str or not 1<=len(ident)<=256):
                raise Unavailable()
            self.rpc.login_id=ident
            self.rpc.deadline=time.monotonic()+native.LOGIN_TTL
            self.state="pending"
            threading.Thread(target=self.complete,args=(self.rpc,),daemon=True).start()
            return {"url":v,"code":code}  # only to the owner's approved UI
        except Exception:
            self.state="unavailable"
            self.drop_rpc()
            raise Unavailable() from None

    def complete(self,rpc):
        try:
            ok=rpc.wait_completion()=="success"
        except Exception:
            ok=False
        with self.lock:
            if self.rpc is not rpc or self.state!="pending":
                return
            try:
                self._pin=self.account_pin() if ok else None
                self.state="ready" if self._pin is not None else "unavailable"
            except Exception:
                self.state="unavailable"
            finally:
                self.drop_rpc()

    def account_pin(self):
        if not native._auth_file(self.root):
            return None
        rpc=native._start_server(self.root,"chatgpt")
        try:
            return self.rpc_account_pin(rpc)
        finally:
            native._close_server(rpc)

    def rpc_account_pin(self,rpc):
        return self.rpc_account_pin_and_plan(rpc)[0]

    def rpc_account_pin_and_plan(self,rpc):
        pin, plan, _ = self.rpc_account_identity(rpc)
        return pin, plan

    def rpc_account_identity(self, rpc):
        account=rpc.send("account/read",{"refreshToken":False},2).get("account")
        if type(account) is not dict or account.get("type")!="chatgpt":
            return None, None, None
        name,workspace=account.get("email"),account.get("workspaceName")
        if not isinstance(name,str) or not name.strip() or (workspace is not None and not isinstance(workspace,str)):
            return None, None, None
        # A change in the provider's displayed identity is an additional stop. This
        # is not an issuer ID and never grants membership or selects a connection.
        pin = hmac.digest(self._salt, json.dumps([name, workspace]).encode(), "sha256")
        return pin, account.get("planType"), name

    def close(self):
        self.state="closed"
        self._pin=None
        self._salt=b""
        try:
            self.drop_rpc()
        finally:
            self.directory.cleanup()


class SelectedAccounts:
    def __init__(self):
        self._lock=threading.Lock()
        self._live={}
        self._seen=set()

    def enroll(self,binding):
        """Only after an explicit new enrollment on the authenticated owner controller."""
        if type(binding) is not Binding:
            raise Unavailable()
        with self._lock:
            if binding.connection in self._seen:
                raise Unavailable()
            p=_Profile(binding)
            self._live[binding.connection]=p
            self._seen.add(binding.connection)

    @contextmanager
    def _profile(self,binding):
        if type(binding) is not Binding:
            raise Unavailable()
        with self._lock:
            p=self._live.get(binding.connection)
        if p is None or p.binding!=binding:
            raise Unavailable()
        with p.lock:
            if p.state=="closed":
                raise Unavailable()
            yield p

    def begin_login(self,binding):
        with self._profile(binding) as p:
            return p.start()

    def state(self,binding):
        with self._profile(binding) as p:
            if p.state=="ready":
                try:
                    current=p.account_pin()
                    if current is None or p._pin is None or not hmac.compare_digest(current,p._pin):
                        return "unavailable"
                except Exception:
                    return "unavailable"
            return p.state

    @contextmanager
    def reserve_reviewed(self,binding,review,*,selected_connection):
        """Reserve just this profile before the existing durable delivery claim.

        Keep this context through commit and the one attempt. Revalidate upstream
        membership, exact export approval and quota using the same binding.
        """
        if (type(binding) is not Binding or not isinstance(review,dict) or
                selected_connection!=binding.connection or review.get("connection_id")!=selected_connection or
                (review.get("provider"),review.get("mode"),review.get("method"))!=("codex",binding.mode,binding.method)
                or review.get("billable") is not False or review.get("state")!="needs_approval" or not isinstance(review.get("digest"),str)
                or not re.fullmatch(r"[a-f0-9]{64}",review["digest"])):
            raise Unavailable()
        reviewed_text=review.get("preview")
        if not isinstance(reviewed_text,str) or not 1<=len(reviewed_text)<=12000:
            raise ValueError("invalid_reviewed_text")
        with self._profile(binding) as p:
            if p.state!="ready":
                raise Unavailable()
            try:
                current=p.account_pin()
                if current is None or p._pin is None or not hmac.compare_digest(current,p._pin):
                    raise Unavailable()
            except Exception:
                raise Unavailable() from None
            spent=False
            active=True
            caller=threading.get_ident()
            def deliver():
                nonlocal spent
                if spent or not active or threading.get_ident()!=caller:
                    raise Unavailable()
                spent=True
                # Preserve the approved text and generation even when a caller retains
                # the handle. Fail after an identity change; never try another profile.
                try:
                    current=p.account_pin()
                except Exception:
                    raise Unavailable() from None
                if current is None or not hmac.compare_digest(current,p._pin):
                    raise Unavailable()
                return native._run_plan(reviewed_text,"subscription",p.root,None,single_attempt=True)
            try:
                yield deliver
            finally:
                active=False

    def disconnect(self,binding):
        with self._profile(binding) as p:
            try:
                p.close()
            finally:
                with self._lock:
                    self._live.pop(binding.connection,None)
