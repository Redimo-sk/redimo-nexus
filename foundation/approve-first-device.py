#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Approve one individually identified fresh installation card. Never returns a session."""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import socket
import struct
import uuid

import pymysql


def approve(rid,fp,owner_socket,db_socket,console_uid):
    if (os.getuid()!=0 or os.geteuid()!=0 or str(uuid.UUID(rid))!=rid or
            not re.fullmatch(r"[a-f0-9]{64}",fp)):
        raise ValueError()
    with socket.socket(socket.AF_UNIX) as channel:
        channel.settimeout(4)
        channel.connect(str(owner_socket))
        _,peer_uid,_ = struct.unpack("3i",channel.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        if peer_uid!=console_uid or peer_uid==0:
            raise ValueError()
        channel.sendall(("FIRST_DEVICE_LOOKUP\n"+rid+" "+fp+"\n").encode("ascii"))
        with channel.makefile("rb") as stream:
            info = json.loads(stream.readline(512))
    if (set(info)!={"instance","principal","digest","remaining"} or type(info["remaining"]) is not int
            or not 1<=info["remaining"]<=300 or not re.fullmatch(r"[0-9a-f]{64}",info["digest"])):
        raise ValueError()
    db = pymysql.connect(unix_socket=str(db_socket),user="root",database="nexus",autocommit=False,
                         connect_timeout=3, read_timeout=5, write_timeout=5)
    try:
        with db.cursor() as cur:
            cur.execute("SELECT instance_id,principal FROM risk_owner_install WHERE singleton=1 FOR UPDATE")
            if cur.fetchone() != (info["instance"],info["principal"]):
                raise ValueError()
            cur.execute("SELECT consumed_at FROM browser_first_install WHERE singleton=1 FOR UPDATE")
            if cur.fetchone() != (None,):
                raise ValueError()
            cur.execute("SELECT instance_id FROM browser_first_open")
            if cur.fetchone() != (info["instance"],):
                raise ValueError()
            cur.execute("SELECT request_id,fingerprint,challenge_digest FROM browser_first_approved")
            previous = cur.fetchone()
            if previous is not None:
                if previous != (rid,fp,info["digest"]):
                    raise ValueError()
            else:
                login = Path("/proc/self/loginuid").read_text().strip()
                audit_uid = int(login) if login.isdecimal() and int(login)<4294967295 else None
                cur.execute("INSERT INTO browser_first_approval(request_id,instance_id,principal,fingerprint,"
                            "challenge_digest,expires_at,issuer_loginuid) VALUES(%s,%s,%s,%s,%s,"
                            "TIMESTAMPADD(SECOND,%s,UTC_TIMESTAMP(6)),%s)",
                            (rid,info["instance"],info["principal"],fp,info["digest"],info["remaining"],audit_uid))
        db.commit()
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request-id",required=True)
    parser.add_argument("--fingerprint",required=True)
    args = parser.parse_args()
    try:
        approve(args.request_id,args.fingerprint,"/run/redimo-nexus/owner.sock","/run/mysqld/mysqld.sock",
                pwd.getpwnam("nexus-console").pw_uid)
    except (OSError,ValueError,TypeError,KeyError,pymysql.MySQLError):
        parser.exit(1,"Poverenie nebolo udelené. Overte odtlačok vybranej karty, platnosť a stav novej inštalácie.\n")
    print("Poverenie vybranej karty zaznamenané. Vlastnícky súhlas potvrdzuje osobitne používateľ.")
