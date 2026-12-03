#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Scan the entire reachable history of one commit or branch before exporting it.

Use a complete local object database. Annotated tags and submodules need separate
review and are rejected. Only explicitly reviewed binary path/digest pairs are
accepted. Inline source exceptions have no authority over this review. Findings
contain object IDs and hashed path references, never excerpts.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from contextlib import contextmanager

from check_distribution import INVENTORY, public_inventory
from check_public import BINARY_EXT, EMAIL_OK, check_text, email_matches, load_deny

LIMIT = 64 * 1024 * 1024


@contextmanager
def objects(root):
    args = ["git", "--no-replace-objects", "-C", str(root)]
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    with subprocess.Popen(args + ["cat-file", "--batch"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as proc:
        def read(oid, expected):
            proc.stdin.write(oid.encode("ascii") + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) != 3 or header[:2] != [oid.encode(), expected.encode()]:
                raise ValueError("unavailable_or_unexpected_git_object")
            size = int(header[2])
            if not 0 <= size <= LIMIT:
                raise ValueError("oversized_git_object")
            data = proc.stdout.read(size)
            if len(data) != size or proc.stdout.read(1) != b"\n":
                raise ValueError("incomplete_git_object")
            algorithm = "sha1" if len(oid) == 40 else "sha256"
            digest = hashlib.new(algorithm)
            digest.update(expected.encode() + b" " + str(size).encode() + b"\0")
            digest.update(data)
            if digest.hexdigest() != oid:
                raise ValueError("git_object_digest_mismatch")
            return data
        try:
            yield read
        finally:
            proc.kill()


def scan(root, ref, deny=(), inventory=INVENTORY):
    if not re.fullmatch(r"(?:[a-fA-F0-9]{7,64}|HEAD|refs/(?:heads|tags)/[A-Za-z0-9._/-]+)",ref):
        raise ValueError("expected_commit_or_full_ref")
    arg = ["git","--no-replace-objects","-C",str(root),"rev-parse","--verify","--end-of-options",ref]
    tip = subprocess.check_output(arg, stderr=subprocess.DEVNULL, env=dict(
        os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0"
    )).decode("ascii").strip()
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})",tip):
        raise ValueError("invalid_git_object_id")
    width = len(tip)//2
    pins = public_inventory(Path(inventory).read_text(encoding="ascii"))
    findings = []
    commits, trees, blobs = set(), set(), {}
    seen_paths = set()
    rejected = set()

    def inspect(oid, part, value, path_hash=None):
        hits = []
        check_text("",value,(),hits,allow_markers=False, match_emails=email_matches)
        # Historical exceptions need an independent review of the exact blob and rule.
        for n,line in enumerate(value.splitlines(),1):
            if any(pattern.search(line) for _,pattern,_ in deny):
                hits.append({"rule":"deny-list","line":n})
        for hit in hits:
            item = {"object":oid,"part":part,"rule":hit["rule"],"line":hit["line"]}
            if path_hash is not None:
                item["path_id"] = path_hash
            findings.append(item)

    def decode(value):
        return value.decode("utf-8-sig",errors="strict")

    def fail(oid,part,reason,path_id):
        key = (oid, part, reason, path_id)
        if key not in rejected:
            rejected.add(key)
            findings.append(dict(object=oid,part=part,rule=reason,path_id=path_id))

    def tree(read,oid,prefix):
        if (oid,prefix) in trees:
            return
        trees.add((oid,prefix))
        data = read(oid,"tree")
        pos = 0
        while pos < len(data):
            end = data.index(b"\0",pos)
            mode,name = data[pos:end].split(b" ",1)
            child = data[end+1:end+1+width].hex()
            pos=end+1+width
            if len(child)!=width*2 or not name or b"/" in name:
                raise ValueError("malformed_tree")
            path = prefix+name
            name_id=hashlib.sha256(path).hexdigest()
            try:
                label=path.decode('utf-8')
            except UnicodeError:
                fail(child,"name","unreviewed_name_encoding",name_id)
                label=""
            if path not in seen_paths:
                seen_paths.add(path)
                inspect(child,"name",label,name_id)
                if any(ord(c)<32 or ord(c)==127 for c in label):
                    fail(child,"name","control_character",name_id)
            if name in (b".", b"..", b".git"):
                fail(child,"name","invalid_git_tree_entry",name_id)
            if mode==b"120000":
                fail(child,"tree","unreviewed_symbolic_link",name_id)
            if mode==b"40000":
                tree(read,child,path+b"/")
                continue
            if mode not in (b"100644",b"100755",b"120000"):
                fail(child,"tree","unreviewed_entry_mode",name_id)
                continue
            if child not in blobs:
                raw=read(child,"blob")
                digest=hashlib.sha256(raw).hexdigest()
                binary=b"\0" in raw or raw.startswith(b"MZ")
                blobs[child]=(digest,binary,raw.startswith(b"MZ"))
                if not binary:
                    try:
                        inspect(child,"blob",decode(raw))
                    except UnicodeError:
                        blobs[child]=(digest,True,False)
            digest,binary,mz=blobs[child]
            extension=Path(label).suffix.lower()
            if binary or extension in BINARY_EXT or extension==".exe":
                expected=pins.get(label.removeprefix("foundation/")) if label.startswith("foundation/") else None
                if mz or extension==".exe":
                    allowed=label=="foundation/NexusSshAskpass.exe" and mz
                else:
                    allowed=extension in BINARY_EXT or binary
                if not allowed or digest!=expected:
                    fail(child,"binary","unreviewed_binary",name_id)

    if ref.startswith('refs/'):
        inspect(tip, 'ref', ref)

    with objects(root) as read:
        pending=[tip]
        while pending:
            oid=pending.pop()
            if oid in commits:
                continue
            commits.add(oid)
            header,body=read(oid,"commit").split(b"\n\n",1)
            lines=header.split(b"\n")
            roots=[line[5:].decode("ascii") for line in lines if line.startswith(b"tree ")]
            if len(roots)!=1:
                raise ValueError("invalid_commit_tree")
            parents=[line[7:].decode("ascii") for line in lines if line.startswith(b"parent ")]
            if not all(re.fullmatch(r"[a-f0-9]{%d}"%(width*2),o) for o in roots+parents):
                raise ValueError("malformed_commit_object_id")
            pending.extend(parents)
            try:
                inspect(oid,"commit",decode(header+b"\n\n"+body))
            except UnicodeError:
                findings.append(dict(object=oid,part="commit",rule="unreviewed_encoding"))
            for role in (b"author",b"committer"):
                identity=[line for line in lines if line.startswith(role+b" ")]
                match=re.fullmatch(rb".* <[^<>@]+@([^<>@ ]+)> -?\d+ [+-]\d{4}",identity[0]) if len(identity)==1 else None
                if not match or not EMAIL_OK.search(match[1].decode("ascii",errors="replace")):
                    findings.append(dict(object=oid,part=role.decode(),rule="commit-identity"))
            tree(read,roots[0],b"")
    counts = dict(commits=len(commits),tree_paths=len(trees),paths=len(seen_paths),blobs=len(blobs))
    return dict(commit=tip,counts=counts,findings=findings)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,required=True)
    parser.add_argument("--ref",required=True)
    parser.add_argument("--deny-file",action="append",default=[])
    options=parser.parse_args()
    try:
        try:
            deny=load_deny(options.deny_file)
        except SystemExit:
            raise ValueError("invalid_private_rules") from None
        result=scan(options.root,options.ref,deny)
    except (OSError,ValueError,RecursionError,subprocess.SubprocessError):
        print('{"error":"incomplete_history_review"}',file=sys.stderr)
        return 2
    print(json.dumps(result,sort_keys=True))
    return int(bool(result["findings"]))


if __name__=="__main__":
    sys.exit(main())
