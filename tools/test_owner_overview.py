# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
import sys
import uuid
from test_design_catalog import main


def exercise(request, key, work, maria):
    path = "/owner-overview"
    assert request(path)[0] == request(path, key)[0] == 403
    terms = request("/consent", key)[1]
    assert request("/consent", key, dict(version=terms["version"], sequence=terms["sequence"], decision="accept"))[0] == 200
    status, initial = request(path, key)
    assert status == 200 and initial["documents"] == {} and initial["measured"].endswith("Z"), (status, initial)
    assert initial["release"]["check_state"] == "never"
    assert set(initial["notifications"]) == {"info", "warning", "critical"}
    assert initial["provider_limits"] == {"version": 3, "services": []}
    def post(action, **params):
        status, reply = request("/change", key, dict(action=action, request_id=str(uuid.uuid4()), **params))
        assert status == 200, (status, reply)
        return reply
    post("create", kind="project", name="Synthetic project")
    tid = next(i["id"] for i in request("/state", key)[1]["item"] if i["name"] == "Synthetic project")
    post("message", thread=tid, body="Synthetic", attachments=[dict(name="fixture.txt", data="YWJj")])
    docs = request("/vector-documents", key, dict(op="status", thread=tid))[1]["documents"]
    assert request(path, key)[1]["documents"] == {"unapproved": 1}
    assert request("/vector-documents", key, dict(op="grant", thread=tid, doc=docs[0]["id"]))[0] == 200
    assert request(path, key)[1]["documents"] == {"approved": 1}
    assert request(path)[0] == 403
    assert request(path, key, {})[0] in (403, 405)
    print("PASS fresh MariaDB+HTTP owner pairing/consent, actual source/alert/time, scoped document and grant states, read-only endpoint")


if __name__ == "__main__":
    main(sys.argv[1], exercise)
