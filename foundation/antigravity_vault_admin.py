# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Product-local bootstrap, called from the existing local vault provision step."""
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess as sp
import tempfile

import local_vault as vault

CRED=Path("/etc/redimo-nexus/credentials/agy-vault.cred")
NAME="nexus-agy-personal"
POLICY='''
path "nexus/data/nexus-agy/antigravity/oauth-personal/+" { capabilities=["create","update","read"] }
path "nexus/metadata/nexus-agy/antigravity/oauth-personal/+" { capabilities=["delete"] }
path "auth/token/renew-self" { capabilities=["update"] }
path "auth/token/lookup-self" { capabilities=["read"] }
'''

def provision(admin):
    if os.geteuid()!=0:raise ValueError("local_admin_required")
    CRED.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    for path in CRED.parents:
        meta=path.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid or meta.st_mode&0o022:raise ValueError("credential_directory")
    cluster=vault.call("GET","sys/seal-status")
    if cluster.get("sealed") is not False:raise ValueError("local_vault_sealed")
    replacing=False
    if os.path.lexists(CRED):
        meta=CRED.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid or stat.S_IMODE(meta.st_mode)!=0o600:raise ValueError("credential_file")
        previous=json.loads(sp.check_output(["/usr/bin/systemd-creds","decrypt","--name=agy-vault",str(CRED),"-"],
                                            stderr=sp.DEVNULL,timeout=15))
        if previous.get("cluster")!=cluster["cluster_id"]:raise ValueError("credential_instance_mismatch")
        try:
            own=vault.call("GET","auth/token/lookup-self",token=previous["token"])["data"]
            if own.get("policies")!=[NAME]:raise ValueError("credential_scope_changed")
            vault.call("POST","auth/token/renew-self",{},previous["token"])
            sp.run(["/usr/bin/systemctl","start","redimo-nexus-agy.service"],check=True,timeout=35)
            return
        except vault.VaultError as error:
            if error.status!=403:raise
            replacing=True
    vault.call("PUT","sys/policies/acl/"+NAME,{"policy":POLICY},admin)
    auth=vault.call("POST","auth/token/create-orphan",{"policies":[NAME],"no_default_policy":True,"renewable":True,
                     "period":"72h","display_name":NAME},admin)["auth"]
    try:
        with tempfile.TemporaryDirectory(dir=CRED.parent) as tmp:
            out=Path(tmp)/"encrypted"
            sp.run(["/usr/bin/systemd-creds","encrypt","--with-key=auto","--name=agy-vault","-",str(out)],
                   input=json.dumps({"token":auth["client_token"],"cluster":cluster["cluster_id"]}).encode("ascii"),
                   stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=30,check=True)
            out.chmod(0o600)
            if replacing:os.replace(out,CRED)
            else:os.link(out,CRED)
    except BaseException:
        vault.call("POST","auth/token/revoke-accessor",{"accessor":auth["accessor"]},admin)
        raise
    sp.run(["/usr/bin/systemctl","restart" if replacing else "start","redimo-nexus-agy.service"],check=True,timeout=35,
           stdout=sp.DEVNULL,stderr=sp.DEVNULL)

def grant_socket():
    s=vault.SOCKET.lstat()
    if not stat.S_ISSOCK(s.st_mode) or os.geteuid()!=0:raise ValueError("local_vault_socket")
    sp.run(["/usr/bin/setfacl","-m","u:%d:rw"%pwd.getpwnam("nexus-agy").pw_uid,str(vault.SOCKET)],
           check=True,timeout=5,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
