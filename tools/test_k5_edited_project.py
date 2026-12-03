# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
"""Standalone SQLite regression: reverting an import must retain subsequent owner edits.
Origin: Codex review repro test_k5_edited_project.py (candidate 8a0d72e, receipt k5-review-receipt.json, HOLD),
taken over unchanged in its checks; added here: the refusal must name the edited project and the run stays accepted."""
import sqlite3
import sys
from pathlib import Path
src=Path(__file__).resolve().parents[1]/"foundation"
sys.path.insert(0,str(src))
import project_import as api
from design_catalog import Catalog
from maria_owner import RequestConflict

with sqlite3.connect(":memory:") as db:
    db.row_factory=sqlite3.Row
    db.executescript((src/"schema.sql").read_text(encoding="utf-8"))
    api.sqlite_schema(db)
    if not db.execute("SELECT COUNT(*) FROM kind WHERE code='project'").fetchone()[0]:
        db.execute("INSERT INTO kind VALUES('project','Project')")
    db.commit()
    tx=Catalog(None,db)
    doc={"schema":1,"projects":[{"id":"edit-proof","name":"Original label","parent":None}]}
    pin=api.digest(api.normalized(doc))
    res=api.execute(tx,False,dict(op="import",document=doc,sha256=pin,confirmed=True))
    db.execute("UPDATE item SET name='New owner label' WHERE kind='project' AND name='Original label'")
    db.commit()
    refusal=None
    try: api.execute(tx,False,dict(op="revert",run_id=res["run_id"],sha256=pin,confirmed=True))
    except RequestConflict as err: refusal=err.args[0]
    retained=db.execute("SELECT COUNT(*) FROM item WHERE name='New owner label'").fetchone()[0]
    print(f"SQLite modified project retained = {retained}, required = 1")
    assert retained==1
    assert refusal=={"reason":"changed_after_import","changed":1,
                     "projects":[{"id":"edit-proof","name":"New owner label","reasons":["renamed"]}]},refusal
    assert db.execute("SELECT state FROM owner_project_import_run WHERE id=?",(res["run_id"],)).fetchone()[0]=="accepted"
    print("PASS edited project survives a refused revert, the refusal names it, the run stays accepted.")
