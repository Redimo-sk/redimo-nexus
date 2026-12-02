# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Versioned local reference material. Nothing is imported during setup."""
import base64
from contextlib import contextmanager
import hashlib
import io
import json
import re
import stat
import zipfile
import zlib


class Conflict(Exception):
    pass


def require(ok):
    if not ok:
        raise ValueError("invalid_catalog")


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result)
        result[key] = value
    return result


def sqlite_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS design_catalog_release(pin TEXT PRIMARY KEY, version TEXT UNIQUE NOT NULL, entries TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS design_catalog_selection(singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL, active_pin TEXT REFERENCES design_catalog_release(pin))")
    db.execute("INSERT OR IGNORE INTO design_catalog_selection VALUES(1,0,NULL)")


def unpack(data):
    require(isinstance(data['pin'],str) and re.fullmatch('[a-f0-9]{64}',data['pin']))
    require(isinstance(data['version'],str) and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,79}',data['version']))
    require(isinstance(data['archive'],str) and len(data['archive']) <= 2800000)
    raw = base64.b64decode(data['archive'],validate=True)
    require(len(raw)<=2*1024*1024 and hashlib.sha256(raw).hexdigest()==data['pin'])
    folder = 'design-catalog/'+data['version']+'/'
    caps = {folder+'catalog.json':1024*1024, folder+'index.html':2*1024*1024}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos=z.infolist()
            require(len(infos)==len(caps) and {i.orig_filename for i in infos}==set(caps))
            for info in infos:
                cap=caps[info.orig_filename]
                require(info.file_size<=cap and not info.flag_bits&1)
                require(info.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED))
                require(stat.S_IFMT(info.external_attr >> 16) in (0,stat.S_IFREG))
                with z.open(info) as stream:
                    material=stream.read(cap+1)
                    require(len(material)==info.file_size)
                if info.orig_filename.endswith('/catalog.json'):
                    doc=json.loads(material.decode('utf-8'),object_pairs_hook=unique_keys)
    except (zipfile.BadZipFile,RuntimeError,RecursionError,NotImplementedError,zlib.error,EOFError) as exc:
        raise ValueError("invalid_archive") from exc
    require(isinstance(doc,dict) and set(doc)=={'schema','version','projects','items'}
            and type(doc['schema']) is int and doc['schema']==1 and doc['version']==data['version'])
    def validate_rows(key, fields, count):
        rows=doc[key]
        require(isinstance(rows,list) and 1<=len(rows)<=count)
        ids=set()
        for row in rows:
            require(isinstance(row,dict) and set(row)==set(fields))
            for field,limit in fields.items():
                value=row[field]
                require(isinstance(value,str) and 0<len(value)<=limit and value==value.strip())
                require(all(ord(c)>=32 for c in value) and value.encode('utf-8'))
            require(row['id'] not in ids)
            ids.add(row['id'])
        return ids
    projects=validate_rows('projects',{'id':200,'name':300,'repository':1500,'revision':200},100)
    validate_rows('items',{'id':250,'name':500,'project':200,'source':2000,'gitBlob':200},2000)
    require(all(row['project'] in projects for row in doc['items']))
    return json.dumps(doc,ensure_ascii=False,separators=(',',':'))


class Catalog:
    def __init__(self,store,db):
        self.store,self.db=store,db

    @contextmanager
    def transaction(self,write=False):
        if self.store:
            with self.store.cursor() as cur:
                def query(sql,args=()):
                    cur.execute(sql.replace('?', '%s'),args)
                    return cur
                yield query
        else:
            with self.db:
                self.db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield self.db.execute

    def snapshot(self):
        with self.transaction() as query:
            row=query("SELECT revision, active_pin, entries FROM design_catalog_selection LEFT JOIN design_catalog_release ON pin=active_pin WHERE singleton=1").fetchone()
            versions=query("SELECT pin,version FROM design_catalog_release ORDER BY version").fetchall()
            payload=json.loads(row['entries']) if row['entries'] else {'items':[], 'projects':[]}
            return dict(revision=row['revision'],active=row['active_pin'],items=payload['items'],projects=payload['projects'],versions=[dict(v) for v in versions])

    def change(self,data):
        require(isinstance(data,dict) and data.get('confirmed') is True)
        importing=data.get('op')=='import'
        require(importing or data.get('op')=='select')
        fields={'op','revision','pin','confirmed'}|({'archive','version'} if importing else set())
        require(set(data)==fields and type(data['revision']) is int and 0<=data['revision']<2**63)
        pin=data['pin']
        require(pin is None and not importing or isinstance(pin,str) and re.fullmatch('[a-f0-9]{64}',pin))
        entries=unpack(data) if importing else None
        with self.transaction(True) as q:
            row=q("SELECT revision,active_pin FROM design_catalog_selection WHERE singleton=1"+(" FOR UPDATE" if self.store else "")).fetchone()
            if row['active_pin']==pin:
                return
            if row['revision']!=data['revision']:
                raise Conflict()
            known=q("SELECT version FROM design_catalog_release WHERE pin=?",(pin,)).fetchone() if pin else None
            if importing and not known:
                if q("SELECT pin FROM design_catalog_release WHERE version=?",(data['version'],)).fetchone():
                    raise Conflict()
                q("INSERT INTO design_catalog_release(pin,version,entries) VALUES(?,?,?)",(pin,data['version'],entries))
            else:
                require(pin is None or known)
            q("UPDATE design_catalog_selection SET revision=revision+1,active_pin=? WHERE singleton=1",(pin,))

    def handle(self,handler,write=False):
        try:
            if write:
                n=int(handler.headers.get('Content-Length',0))
                require(handler.headers.get_content_type()=='application/json' and 0<n<=2810000)
                self.change(json.loads(handler.rfile.read(n),object_pairs_hook=unique_keys))
            result=self.snapshot()
        except Conflict:
            return handler.respond(409,b'{"error":"catalog_changed"}')
        except (ValueError,TypeError,KeyError,RecursionError):
            return handler.respond(400,b'{"error":"invalid_catalog"}')
        handler.respond(200,json.dumps(result).encode())
