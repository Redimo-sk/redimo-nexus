# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""First-install proof of possession. Approval is a separate root-only DB capability."""
import base64
import hashlib
import json
import pwd
import re
import secrets
import threading
import time
import uuid

from maria_owner import DatabaseUnavailable
from risk_consent import unix_actor

TTL = 300


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unpack(value, size):
    if not isinstance(value,str) or not re.fullmatch(r"[a-zA-Z0-9_-]+",value) or len(value) != (size*8+5)//6:
        raise ValueError()
    result = base64.urlsafe_b64decode(value+"="*((-len(value))%4))
    if len(result) != size or b64(result) != value:
        raise ValueError()
    return result


def now():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class DeviceError(Exception):
    def __init__(self,status):
        self.status = status


class FirstDevice:
    def __init__(self,store,sessions):
        self.store = store
        self.sessions = sessions
        self.lock = threading.Lock()
        self.pending = {}
        self.bucket = {}
        self.sessions.remembered = self

    def limit(self, name, maximum):
        moment = now()
        start,count = self.bucket.get(name,(moment,0))
        if moment-start >= 60:
            start,count = moment,0
        if count >= maximum:
            raise DeviceError(429)
        self.bucket[name] = (start,count+1)

    @staticmethod
    def public_key(value):
        from cryptography.exceptions import UnsupportedAlgorithm
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        raw = unpack(value,91)
        try:
            key = serialization.load_der_public_key(raw)
        except UnsupportedAlgorithm:
            raise ValueError() from None
        if (not isinstance(key,ec.EllipticCurvePublicKey) or not isinstance(key.curve,ec.SECP256R1)
                or key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)!=raw):
            raise ValueError()
        return key,raw

    def request(self,payload):
        if set(payload) != {"public_key"}:
            raise ValueError()
        with self.lock:
            self.limit("new",20)
            key,raw = self.public_key(payload["public_key"])
            with self.store.cursor() as cur:
                cur.execute("SELECT instance_id,principal FROM browser_first_open")
                fresh = cur.fetchone()
            if not fresh:
                raise DeviceError(403)
            moment = now()
            self.pending = {rid:x for rid,x in self.pending.items() if x["expiry"]>moment}
            if len(self.pending)>=40:
                raise DeviceError(429)
            rid = str(uuid.uuid4())
            fp = hashlib.sha256(raw).hexdigest()
            challenge = hashlib.sha256(b"Nexus first browser v1\0"+fresh["instance_id"].encode("ascii")+
                                       uuid.UUID(rid).bytes+raw+secrets.token_bytes(32)).digest()
            self.pending[rid] = dict(key=key,fp=fp,challenge=challenge,expiry=moment+TTL,
                                     instance=fresh["instance_id"],actor=fresh["principal"])
            return dict(request_id=rid,fingerprint=fp,challenge=b64(challenge),expires_in=TTL)

    def get(self,rid):
        if not isinstance(rid,str) or len(rid)!=36 or str(uuid.UUID(rid))!=rid:
            raise ValueError()
        item = self.pending.get(rid)
        if not item or item["expiry"]<=now():
            self.pending.pop(rid,None)
            raise DeviceError(410)
        return item

    def lookup(self,rid,fp):
        # Called only by the root peer on the local Unix socket.
        with self.lock:
            item = self.get(rid)
            if "operation" in item or fp != item["fp"]:
                raise DeviceError(403)
            return dict(instance=item["instance"],principal=item["actor"],digest=hashlib.sha256(item["challenge"]).hexdigest(),
                        remaining=max(0,int(item["expiry"]-now())))

    def claim(self,payload):
        if set(payload) not in ({"request_id"},{"request_id","signature"}):
            raise ValueError()
        rid = payload["request_id"]
        with self.lock:
            self.limit("claim",240)
            item = self.get(rid)
            if "operation" in item:
                raise DeviceError(403)
            with self.store.cursor() as cur:
                cur.execute("SELECT instance_id FROM browser_first_open")
                fresh = cur.fetchone()
                if not fresh or fresh["instance_id"]!=item["instance"]:
                    raise DeviceError(403)
                ch = hashlib.sha256(item["challenge"]).hexdigest()
                cur.execute("SELECT principal FROM browser_first_approved WHERE request_id=%s AND fingerprint=%s AND challenge_digest=%s",
                            (rid,item["fp"],ch))
                grant = cur.fetchone()
            if not grant:
                return 202,{"state":"pending"}
            if "signature" not in payload:
                return 200,{"state":"approved"}
            self.verify(item,payload["signature"])
            actor = grant["principal"]
            parts = actor.split(":",2)
            if len(parts)!=3 or parts[0]!="unix" or not parts[1].isdecimal():
                raise DeviceError(403)
            uid = int(parts[1])
            try:
                account = pwd.getpwuid(uid)
            except KeyError:
                raise DeviceError(403) from None
            if uid<=0 or parts[2]!=account.pw_name or actor!=item["actor"] or now()>=item["expiry"]:
                raise DeviceError(403)
            with self.store.cursor() as cur:
                cur.execute("CALL browser_first_consume(%s,%s,%s)",(rid,item["fp"],ch))
                if (cur.fetchone() or {}).get("principal")!=actor:
                    raise DeviceError(403)
            self.pending.clear()
            token = self.sessions.device_session(uid,item["instance"])
            if not token:
                raise DeviceError(403)
            return 200,{"session":token}

    @staticmethod
    def verify(item,signature):
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec,utils
        sig = unpack(signature,64)
        try:
            item["key"].verify(utils.encode_dss_signature(int.from_bytes(sig[:32],"big"),int.from_bytes(sig[32:],"big")),
                               item["challenge"],ec.ECDSA(hashes.SHA256()))
        except InvalidSignature:
            raise DeviceError(403) from None

    @staticmethod
    def principal(uid):
        return unix_actor(uid)

    def valid(self,uid,binding):
        instance,fp,tls = binding
        with self.store.cursor() as cur:
            cur.execute("SELECT 1 FROM browser_owner_device_current WHERE instance_id=%s AND principal=%s "
                        "AND fingerprint=%s AND tls_digest=%s",(instance,self.principal(uid),fp,tls))
            return bool(cur.fetchone())

    def forget(self,uid,fp):
        with self.store.cursor() as cur:
            cur.execute("CALL browser_owner_device_forget(%s,%s)",(self.principal(uid),fp))

    def personal(self,payload,tls,claim=False):
        if not claim:
            op = payload.get("operation")
            if op not in ("enroll","resume","forget","availability") or set(payload) != (
                    {"operation"} if op=="availability" else {"operation","public_key"}):
                raise ValueError()
            with self.lock:
                self.limit("personal",60)
                with self.store.cursor() as cur:
                    cur.execute("SELECT instance_id,principal FROM risk_console_binding")
                    actor = cur.fetchone()
                if not actor:
                    raise DeviceError(403)
                instance = actor["instance_id"]
                if op=="availability":
                    return {"instance":instance,"certificate":tls}
                key, raw = self.public_key(payload["public_key"])
                rid = str(uuid.uuid4())
                fp = hashlib.sha256(raw).hexdigest()
                challenge = hashlib.sha256(b"Nexus personal device v1\0"+op.encode()+uuid.UUID(rid).bytes+
                                           uuid.UUID(instance).bytes+bytes.fromhex(tls)+raw+secrets.token_bytes(32)).digest()
                moment = now()
                self.pending = {r:v for r,v in self.pending.items() if v["expiry"]>moment}
                if len(self.pending)>=40:
                    raise DeviceError(429)
                self.pending[rid]=dict(operation=op,key=key,fp=fp,challenge=challenge,expiry=moment+90,
                                       instance=instance,actor=actor["principal"],tls=tls)
                return {"request_id":rid,"challenge":b64(challenge),"instance":instance,"certificate":tls}
        with self.lock:
            self.limit("personal-claim",80)
            rid = payload.get("request_id")
            item = self.get(rid)
            op = item.get("operation")
            expected = {"operation","request_id","signature"}
            if op=="enroll":
                expected.add("code")
            if not op or op!=payload.get("operation") or set(payload)!=expected or tls!=item["tls"]:
                raise DeviceError(403)
            del self.pending[rid]
            self.verify(item,payload["signature"])
            binding=(item["instance"],item["fp"],tls)
            def enroll(uid):
                principal=self.principal(uid)
                if principal!=item["actor"] or now()>=item["expiry"]:
                    raise DeviceError(403)
                with self.store.cursor() as cur:
                    cur.execute("CALL browser_owner_device_remember(%s,%s,%s,%s)",
                                (binding[0],principal,binding[1],tls))
                return binding
            if op=="enroll":
                token=self.sessions.exchange(payload["code"],enroll)
            else:
                parts=item["actor"].split(":",2)
                if len(parts)!=3 or parts[0]!="unix" or not parts[1].isdecimal():
                    raise DeviceError(403)
                uid=int(parts[1])
                if uid<=0 or not self.valid(uid,binding) or now()>=item["expiry"]:
                    raise DeviceError(403)
                if op=="forget":
                    self.forget(uid,binding[1])
                    return {"forgotten":True}
                token=self.sessions.device_session(uid,binding)
            if not token:
                raise DeviceError(403)
            return {"session":token}

    @staticmethod
    def direct_certificate(handler):
        import lan_tls as lan
        # The shared loopback launcher connects by IP; persistent keys require a
        # dedicated DNS origin with the owner's configured trusted certificate.
        cfg=json.loads(lan.CONFIG.read_bytes())
        name=cfg.get("hostname")
        if (cfg.get("mode")!="vault" or not name or not handler.https() or
                handler.headers.get("Host")!=f"{lan.hostname(name)}:{lan.PORT}"):
            raise DeviceError(403)
        receipt=json.loads((lan.RUN/"public.json").read_bytes())
        if receipt.get("url")!=f"https://{name}:{lan.PORT}/" or not re.fullmatch("[0-9a-f]{64}",receipt.get("sha256","")):
            raise DeviceError(403)
        return receipt["sha256"]

    def http(self,handler):
        try:
            sizes = handler.headers.get_all("Content-Length",[])
            if (len(sizes)!=1 or not sizes[0].isdecimal() or not 1<=int(sizes[0])<=512
                    or "Transfer-Encoding" in handler.headers or handler.headers.get_content_type()!="application/json"):
                raise ValueError()
            payload = json.loads(handler.rfile.read(int(sizes[0])))
            if not isinstance(payload,dict):
                raise ValueError()
            if "operation" in payload:
                status,body = 200,self.personal(payload,self.direct_certificate(handler),
                                                handler.path=="/browser/device/claim")
            elif handler.path == "/browser/device/request":
                status,body = 200,self.request(payload)
            else:
                status,body = self.claim(payload)
        except DeviceError as exc:
            status,body = exc.status,{"error":"device_enrollment_unavailable"}
        except (ValueError,TypeError):
            status,body = 400,{"error":"invalid_device_request"}
        except (OSError,ImportError,KeyError,DatabaseUnavailable):
            status,body = 503,{"error":"device_enrollment_unavailable"}
        handler.respond(status,json.dumps(body).encode("ascii"))
