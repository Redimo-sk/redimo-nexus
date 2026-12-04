# SPDX-License-Identifier: AGPL-3.0-only
"""Generate the unnumbered K3 classification expansion using only schema metadata."""
import argparse
import hashlib
from pathlib import Path
import runpy

GENERATOR = "220ca8c0919785e2e949ebb870ba373819c9dfbe1b0cacb6792207ffd4f5ee37"
TABLES = {
    "manager_pickup_reader": ("T3", "audit_chain", "collecting personal lease bound to the task receipt"),
    "manager_pickup_reply": ("T3", "while_active", "worker free-text reply and recording time for the collected task"),
    "owner_thread_primary_change": ("T3", "audit_chain", "owner choice or removal of the primary recipient at a conversation revision"),
    "owner_message_primary_receipt": ("T2", "while_active", "message reference to the recorded primary-recipient revision"),
    "manager_pair_effect": ("T2", "while_active", "per-recipient execution receipt and replay protection"),
    "manager_pair_review": ("T3", "audit_chain", "review of a specific manager message export"),
    "manager_pair_scope": ("T2", "while_active", "project and policy scope of the conversation"),
    "manager_pair_target": ("T2", "while_active", "routing of an addressed message to an enrolled manager"),
    "manager_public_pickup": ("T3", "audit_chain", "personal approval and one-time pickup receipt"),
    "mcp_launch_lease": ("T3", "short_lived", "time-limited native process attachment"),
    "mcp_terminal_account": ("T3", "while_active", "personal terminal account nomination"),
    "mcp_terminal_confirmed_project": ("T3", "while_active", "project personally confirmed for an enrolled account"),
    "mcp_terminal_suspension": ("T3", "short_lived", "suspended account generation awaiting revalidation"),
    "task_agent_presence": ("T3", "short_lived", "presence of an identified personal process"),
    "team_pilot_setting": ("T1", "installation", "locally enabled pilot modes"),
}
# Per-column additions to the first-match column rules of K3. Unlisted columns inherit the table default.
EXCEPTIONS = {
    "connection_id": ("T3", "correlates an enrolled personal account across records"),
    "source_sha256": ("T3", "fingerprint derived from the source message"),
    "export_sha256": ("T3", "fingerprint derived from reviewed message content"),
    "approval": ("T3", "fingerprint of a specific personal approval"),
    "export_text": ("T3", "reviewed free text; may contain personal data"),
    "db_login": ("T3", "login of the reviewer"),
    "agent_id": ("T3", "links a personal session to its agent"),
    "seat_id": ("T3", "links a personal session to its enrolled seat"),
    "end_reason": ("T3", "text associated with the end of a personal session"),
    "account_pin": ("T4", "account verification material; restricted to the enrolled identity"),
    "lease_uuid": ("T4", "security-sensitive native lease handle"),
    "superseded_by": ("T4", "handle of the replacement native lease"),
    "session_id": ("T4", "handle of the live native lease behind presence"),
}

def generate(generator, socket):
    if hashlib.sha256(generator.read_bytes()).hexdigest() != GENERATOR:
        raise ValueError("Unexpected K3 generator revision")
    k3 = runpy.run_path(str(generator))
    columns = {}
    for table, column in k3["query"](socket, """SELECT c.TABLE_NAME,c.COLUMN_NAME
          FROM COLUMNS c JOIN TABLES t USING(TABLE_SCHEMA,TABLE_NAME)
          WHERE c.TABLE_SCHEMA='nexus' AND t.TABLE_TYPE='BASE TABLE' ORDER BY c.TABLE_NAME,c.ORDINAL_POSITION"""):
        if table in TABLES:
            columns.setdefault(table, []).append(column)
    names = sorted(f"{table}.{col}\n" for table, names in columns.items() for col in names)
    if hashlib.sha256("".join(names).encode()).hexdigest() != "e39fa3f430fb14a085694e5d870f6921a98adbbc22a818af67d5c673f8e222c7":
        raise ValueError("The reviewed set of 79 column names has changed; review its classes")
    classify = k3["classify"]
    classify.__globals__["TABLES"] = TABLES
    rows = {(t,c):(k,r,p) for t,c,k,r,p in classify(columns)}
    for table, names in columns.items():
        default, retention, _ = TABLES[table]
        for name in names:
            if name in EXCEPTIONS:
                cls, purpose = EXCEPTIONS[name]
                old_cls = rows.get((table,name), (default,))[0]
                if cls < max(default, old_cls):
                    raise ValueError(f"Classification downgrade: {table}.{name}")
                rows[table,name] = (cls, retention, purpose)
    body = ",\n".join("  (" + ", ".join(k3["lit"](v) for v in (t,c,*v)) + ")"
                       for (t,c),v in sorted(rows.items()))
    return """-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Generated from schema metadata. Assign the actual migration unit before release.
USE nexus;
DELIMITER //
BEGIN NOT ATOMIC
 DECLARE unit CHAR(4);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; DROP TEMPORARY TABLE IF EXISTS k3_team_class_delta; RESIGNAL; END;
 IF '@UNIT_ID@' NOT REGEXP '^[0-9]{4}$' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unassigned classification unit'; END IF;
 SET unit='@UNIT_ID@';
 DROP TEMPORARY TABLE IF EXISTS k3_team_class_delta;
 CREATE TEMPORARY TABLE k3_team_class_delta LIKE data_class;
 INSERT INTO k3_team_class_delta(table_name,column_name,class,retention_profile,purpose,unit_id)
 SELECT v.*,unit FROM (VALUES
""" + body + """
 ) AS v;
 START TRANSACTION;
 IF EXISTS (SELECT 1 FROM k3_team_class_delta d JOIN data_class a USING(table_name,column_name)
            WHERE BINARY a.class<>BINARY d.class OR BINARY a.retention_profile<>BINARY d.retention_profile
               OR BINARY a.purpose<>BINARY d.purpose OR BINARY a.unit_id<>BINARY d.unit_id) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='conflicting pre-existing classification';
 END IF;
 INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
 SELECT d.table_name,d.column_name,d.class,d.retention_profile,d.purpose,d.unit_id FROM k3_team_class_delta d
 WHERE NOT EXISTS (SELECT 1 FROM data_class a WHERE a.table_name=d.table_name AND a.column_name=d.column_name);
 DROP TEMPORARY TABLE k3_team_class_delta;
 COMMIT;
END//
DELIMITER ;
"""

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("generator", type=Path)
    cli.add_argument("socket")
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    args.output.write_text(generate(args.generator,args.socket),encoding="utf-8",newline="\n")
