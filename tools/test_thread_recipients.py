#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Run with the console's Unix account and an isolated MariaDB socket, seeded with a 3-manager roster."""
import sys
import uuid
from unittest.mock import patch
from maria_owner import OwnerStore, RecipientUnavailable, RequestConflict

def rejected(kind, f):
    try:
        f()
    except kind:
        return
    raise AssertionError("Unexpected success")

def test(socket):
    store = OwnerStore(socket)
    connected = {"codex", "claude", "qwen", "meta"}
    def health(slots):
        return {s["provider_key"] for s in slots if s["provider_key"] in connected}
    # Availability and accounts are simulated. Normal server-side SQL and storage use the real owner role.
    with patch("maria_owner.connected_recipients",health):
        view = store.state(participants=True)
        first = view["first"]
        members = next(t["recipients"] for t in view["item"] if t["id"]==first)
        assert {m["provider_key"] for m in members} == {"codex","claude","qwen"}
        entry = {"request_id":str(uuid.uuid4()),"thread":first,"action":"message","body":"Skúška",
                 "attachments":[{"name":"example.txt","data":"QUJD"}],"recipients":["claude","qwen"]}
        first_post = store.post_addressed(entry)
        assert first_post["agent_received"] is False
        mid = first_post["message_id"]
        connected.remove("qwen")
        assert store.post_addressed(dict(entry,recipients=["qwen","claude"])) == first_post
        rejected(RecipientUnavailable, lambda:store.post_addressed(dict(entry,request_id=str(uuid.uuid4()))))
        rejected(RecipientUnavailable, lambda:store.post_addressed(dict(entry,request_id=str(uuid.uuid4()),recipients=["codex","meta"])))
        rejected(RequestConflict, lambda:store.post_addressed(dict(entry,recipients=["codex","claude"])))
        rejected(RequestConflict, lambda:store.post_addressed(dict(entry,attachments=[{"name":"example.txt","data":"REVG"}])))
        rejected(ValueError, lambda:store.post_addressed(dict(entry,recipients=["codex","codex"])))
        project = store.change({"action":"create","kind":"project","request_id":str(uuid.uuid4()),"name":"Fixture"})
        rejected(RecipientUnavailable, lambda:store.post_addressed(dict(entry,thread=project,request_id=str(uuid.uuid4()),recipients=["codex"])))
        view = store.state(participants=True)
        assert next(t["recipients"] for t in view["item"] if t["id"]==project)==[]
        assert [m["id"] for m in view["message"]]==[mid]
        msg = view["message"][0]
        assert msg["recipients"]==["claude","qwen"] and len(msg["attachments"])==1
        print("PASS 2/3 local recipients, ready nonmember, stale connection, retry after disconnect, changed set/bytes, no project inheritance; one message, one upload.")
if __name__=="__main__":
    if len(sys.argv)==2:
        test(sys.argv[1])
    else:
        store=OwnerStore(sys.argv[1])
        with patch("maria_owner.connected_recipients",lambda slots:{s["provider_key"] for s in slots}):
            project=next(i for i in store.state(participants=True)["item"] if i["project"])
            assert [v["provider_key"] for v in project["recipients"]]==["codex"]
            payload={"action":"message","thread":project["id"],"request_id":str(uuid.uuid4()),
                     "body":"Local project receipt","recipients":["codex"]}
            assert store.post_addressed(payload)["recipients"]==["codex"]
            rejected(RecipientUnavailable,lambda:store.post_addressed(dict(payload,request_id=str(uuid.uuid4()),recipients=["claude"])))
