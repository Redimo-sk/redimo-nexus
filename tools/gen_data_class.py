#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Generate foundation/data-class.sql: the data class of every table and of every sensitive column.

Classes: T0 public, T1 operational, T2 confidential business, T3 personal data or free text, T4 secret (only a
reference to the vault may be stored). Every table needs an entry in TABLES (class, retention profile, purpose), so a
new table cannot ship unclassified. Columns whose name marks personal data, free text, network addresses, money or a
vault reference get their own row. `nexus_migrate.py classes` lists every column without a class.

  gen_data_class.py SOCKET [--check] [--file PATH]   (MariaDB client on PATH, schema nexus installed)
"""
import argparse
from pathlib import Path
import re
import subprocess
import sys

OUT = Path(__file__).resolve().parents[1] / "foundation" / "data-class.sql"
UNIT = "0037"  # provisional: the final number is assigned at merge

# table: (default class, retention profile, purpose). Retention profiles are names; their periods are set in the
# retention policy (part 4 of K3 for measurements), not here.
TABLES = {
    # register of the installation
    "schema_migration": ("T1", "installation", "schema units applied to this installation"),
    "schema_release": ("T1", "installation", "releases that ran the schema runner"),
    "data_class": ("T1", "installation", "data class of every table and column"),
    "instance_identity": ("T1", "installation", "identity of this installation"),
    "audit_log": ("T1", "audit_chain", "append-only audit chain of owner decisions, access and configuration"),
    "audit_head": ("T1", "audit_chain", "serialisation point of the audit chain"),
    "audit_checkpoint": ("T1", "audit_chain", "verified checkpoints of the audit chain"),
    "audit_pending": ("T1", "short_lived", "audited writes waiting to be sealed into the chain"),
    "audit_gap": ("T1", "audit_chain", "audited writes whose pending audit row failed"),
    "audit_log_ip": ("T3", "ip_14d", "client address of an audit row, removed after 14 days"),
    # people, organisation, access
    "person": ("T3", "while_active", "persons known to the installation"),
    "identity": ("T1", "while_active", "credentials of persons, agents, bots and devices; secrets only as vault references"),
    "org_unit": ("T2", "while_active", "organisation structure"),
    "role": ("T2", "while_active", "roles of the organisation"),
    "role_assignment": ("T1", "while_active", "who holds which role"),
    "project": ("T2", "while_active", "projects"),
    "project_member": ("T1", "while_active", "membership of projects"),
    "trust_level": ("T0", "release", "trust levels shipped with the release"),
    # providers, subscriptions, seats
    "provider": ("T1", "while_active", "AI and service providers"),
    "provider_rule": ("T1", "while_active", "terms of use decisions per provider product"),
    "subscription": ("T2", "accounting", "paid subscriptions"),
    "payment_event": ("T2", "accounting", "payments of subscriptions"),
    "seat": ("T1", "while_active", "seats of subscriptions"),
    "seat_limit_window": ("T1", "measurement", "measured usage windows of seats"),
    "agent": ("T1", "while_active", "AI agents"),
    "bot": ("T1", "while_active", "bots"),
    "app_client": ("T1", "while_active", "installed client applications"),
    # devices
    "device": ("T1", "while_active", "devices of the installation"),
    "device_interface": ("T1", "while_active", "network interfaces of devices"),
    "device_capacity": ("T1", "measurement", "measured capacity of devices"),
    # import of an older installation
    "import_run": ("T1", "import_review", "runs of the import from an older installation"),
    "import_record": ("T3", "import_review", "raw imported rows until the owner reviewed them"),
    "import_conflict": ("T3", "import_review", "conflicts found by the import and their decisions"),
    "owner_imported_project": ("T1", "while_active", "projects accepted from an import"),
    # owner console
    "owner_thread": ("T1", "while_active", "conversation threads of the owner"),
    "owner_message": ("T3", "while_active", "messages of the owner"),
    "owner_message_recipient": ("T1", "while_active", "recipients of messages"),
    "owner_message_upload": ("T3", "while_active", "attachments of messages"),
    "attachment_reader_request": ("T1", "while_active", "requests to read attachments and their decisions"),
    "owner_migration_attempt": ("T3", "while_active", "migration requests to providers and their replies"),
    "owner_goal_revision": ("T3", "while_active", "goals the owner set for a thread"),
    "owner_notification": ("T3", "while_active", "notifications shown to the owner"),
    "notification_publisher": ("T1", "release", "modules allowed to publish notifications"),
    "notification_release_state": ("T1", "release", "update state of the release"),
    "notification_topology_evidence": ("T1", "release", "evidence of verified update nodes"),
    "owner_setup_decision": ("T1", "while_active", "setup decisions of the owner"),
    "owner_setup_manager": ("T1", "while_active", "managers chosen during setup"),
    "owner_setup_lock": ("T1", "installation", "serialisation point of the setup"),
    "owner_manager_identity": ("T1", "while_active", "explicit manager links of providers"),
    "owner_public_handbook": ("T0", "release", "public handbook shipped with the release"),
    "owner_handbook_topic": ("T0", "release", "public handbook topics shipped with the release"),
    "l0_provider_slot": ("T1", "while_active", "provider slots of the manager level"),
    "l0_provider_proposal": ("T1", "while_active", "providers proposed by the owner"),
    "design_catalog_release": ("T0", "release", "design catalogue shipped with the release"),
    "design_catalog_selection": ("T1", "while_active", "selected design catalogue"),
    "vector_document_grant": ("T1", "while_active", "approval of documents for the vector index"),
    # readiness of agents
    "readiness_connection": ("T1", "while_active", "connections of agents reporting readiness"),
    "readiness_report": ("T1", "measurement", "readiness reports of agents"),
    "readiness_selected": ("T1", "while_active", "selected readiness connections"),
    "readiness_personal_host": ("T1", "while_active", "personal host of the owner"),
    "readiness_personal_slot": ("T1", "while_active", "personal agent slots"),
    "readiness_personal_seat": ("T1", "while_active", "personal seats"),
    "readiness_l0_grant": ("T1", "while_active", "time-limited manager access to threads"),
    # first browser, consent
    "browser_first_install": ("T1", "installation", "one-time first browser enrolment window"),
    "browser_first_approval": ("T1", "short_lived", "first browser approvals"),
    "browser_owner_device": ("T1", "short_lived", "browsers enrolled by the owner"),
    "browser_password_setup": ("T1", "installation", "one-time password bootstrap"),
    "risk_owner_install": ("T1", "installation", "binding of the owner to this installation"),
    "risk_owner_terms": ("T0", "release", "risk statements shown to the owner"),
    "risk_owner_decision": ("T1", "audit_chain", "risk decisions of the owner"),
    # task ledger
    "m3_task": ("T1", "while_active", "task ledger"),
    "m3_task_event": ("T1", "audit_chain", "events of the task ledger"),
    "m3_outbox": ("T1", "short_lived", "outbox of the task ledger"),
    "m3_shadow_worker_scope": ("T1", "while_active", "scope of shadow workers"),
    "manager_thread_epoch": ("T1", "while_active", "conversation epochs of manager threads"),
    # manager decisions and votes
    "l0_provider_family": ("T1", "while_active", "provider families of the manager level"),
    "l0_decision_voter": ("T1", "while_active", "managers that may vote"),
    "l0_proposal": ("T2", "while_active", "proposals put to a vote of the managers"),
    "l0_proposal_version": ("T2", "audit_chain", "versions of proposals"),
    "l0_proposal_elector": ("T1", "audit_chain", "electors of a proposal version"),
    "l0_vote": ("T1", "audit_chain", "votes of the managers"),
    "l0_outage_evidence": ("T1", "audit_chain", "evidence of a manager outage during a vote"),
    "l0_owner_decision": ("T1", "audit_chain", "owner decisions on proposals"),
    "l0_execution": ("T1", "audit_chain", "execution of decided proposals"),
    "l0_verification": ("T1", "audit_chain", "verification of executions"),
    "l0_decision_event": ("T1", "audit_chain", "append-only events of the decision process"),
    # manager messages
    "manager_export_policy": ("T1", "while_active", "export policy of manager messages"),
    "manager_export_reporter_scope": ("T1", "while_active", "scope of the reporters of manager messages"),
    "manager_export_review": ("T1", "audit_chain", "owner reviews of manager message exports"),
    "manager_message_effect": ("T1", "while_active", "effects of delivered manager messages"),
    # task book
    "task_state_transition": ("T0", "release", "allowed state transitions shipped with the release"),
    "task": ("T2", "while_active", "tasks of the task book"),
    "task_request": ("T2", "while_active", "requests behind tasks"),
    "task_assignment": ("T1", "while_active", "assignments of tasks"),
    "task_dependency": ("T1", "while_active", "dependencies between tasks"),
    "task_agent_binding": ("T1", "while_active", "bindings of agents in the task book"),
    "task_agent_scope": ("T1", "while_active", "scope of agents in the task book"),
    "task_event": ("T1", "audit_chain", "append-only events of tasks"),
    "task_delivery": ("T1", "audit_chain", "append-only deliveries of tasks"),
    "task_outbox": ("T1", "short_lived", "outbox of the task book"),
    "task_mirror_event": ("T1", "short_lived", "queue mirroring first plans into the task book"),
    "task_mirror_applied": ("T1", "short_lived", "mirror events already applied"),
    "task_mirror_processor": ("T1", "installation", "serialisation point of the mirror processor"),
    "task_mirror_failure": ("T1", "short_lived", "failed mirror attempts kept for reconciliation"),
}

# Column rules, first match wins: (regex on the column name, class, retention profile or None for the table's, purpose).
COLUMNS = (
    (r"^secret_ref$", "T4", None, "reference to the vault entry; never the secret"),
    (r"^client_ip$|^last_ip$", "T3", "ip_14d", "network address of a person or device"),
    (r"^mac$", "T3", None, "hardware address of a device"),
    (r"^(display_name|principal|os_user|keycloak_subject|actor_ref|issuer_loginuid|login_name|login_identity|"
     r"holder|account_label|payer_label|verified_by|decided_by|approved_by|created_by)$",
     "T3", None, "identifies a person or an account"),
    (r"^(body|title|detail|detail_json|goal_text|reply|name|content|specification|guidance|decision_note|"
     r"value_a|value_b|row_json|clause_summary|description|evidence|brief|guide|migration_task|statement_text)$",
     "T3", None, "free text; may contain personal data"),
    (r"(^|_)(person_id|owner_id|owner_person_id|primary_user_person_id|holder_person_id)$",
     "T3", None, "reference to a person"),
    (r"^(price_amount|amount|amount_eur|currency|plan_name|billing_kind|price_includes_vat)$",
     "T2", None, "price and payment"),
)
# Release tables keep their public class for text columns (they are shipped with the release, not entered).
PUBLIC_TEXT = {"T0"}


def query(sock, sql):
    out = subprocess.run(["mariadb", "--no-defaults", "--protocol=socket", "--socket=" + sock, "--batch", "--raw",
                          "--skip-column-names", "information_schema", "-e", sql],
                         capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return [line.split("\t") for line in out.splitlines()]


def lit(text):
    assert "'" not in text and "\\" not in text, text
    return "'%s'" % text


def classify(columns):
    rows = []
    for table in sorted(columns):
        if table not in TABLES:
            raise SystemExit("table %s has no data class: add it to TABLES in tools/gen_data_class.py" % table)
        cls, retention, purpose = TABLES[table]
        rows.append((table, "", cls, retention, purpose))
        for column in columns[table]:
            for pattern, ccls, cret, cpurpose in COLUMNS:
                if re.search(pattern, column):
                    if cls in PUBLIC_TEXT and ccls == "T3" and "free text" in cpurpose:
                        break
                    rows.append((table, column, ccls, cret or retention, cpurpose))
                    break
    gone = sorted(set(TABLES) - set(columns))
    if gone:
        raise SystemExit("TABLES lists tables that are not in the schema: " + ", ".join(gone))
    return rows


def generate(sock):
    columns = {}
    for table, column in query(sock, "SELECT c.TABLE_NAME, c.COLUMN_NAME FROM COLUMNS c JOIN TABLES t USING "
                                     "(TABLE_SCHEMA, TABLE_NAME) WHERE c.TABLE_SCHEMA = 'nexus' AND t.TABLE_TYPE = "
                                     "'BASE TABLE' ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION"):
        columns.setdefault(table, []).append(column)
    rows = classify(columns)
    head = ("-- SPDX-License-Identifier: AGPL-3.0-only\n"
            "-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO\n"
            "-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md\n"
            "-- GENERATED by tools/gen_data_class.py from a clean installation. Do not edit by hand. No data, no secrets.\n"
            "-- Data class of every table (column_name '') and of every sensitive column (classification of information).\n"
            "-- Safe to run again; a later run updates class, retention and purpose.\n"
            "-- Inherit the instance replication policy.\n"
            "USE nexus;\n"
            "INSERT INTO data_class (table_name, column_name, class, retention_profile, purpose, unit_id) VALUES\n")
    body = ",\n".join("  (%s, %s, %s, %s, %s, %s)" % (lit(t), lit(c), lit(k), lit(r), lit(p), lit(UNIT))
                      for t, c, k, r, p in rows)
    tail = ("\nON DUPLICATE KEY UPDATE class = VALUES(class), retention_profile = VALUES(retention_profile),\n"
            "  purpose = VALUES(purpose);\n")
    return head + body + tail, rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("socket")
    parser.add_argument("--check", action="store_true", help="exit 1 when the committed file differs")
    parser.add_argument("--file", type=Path, default=OUT)
    args = parser.parse_args(argv)
    text, rows = generate(args.socket)
    if args.check:
        same = args.file.exists() and args.file.read_text(encoding="utf-8") == text
        print("data-class.sql", "up to date" if same else "OUT OF DATE")
        return 0 if same else 1
    args.file.write_text(text, encoding="utf-8", newline="\n")
    counts = {}
    for row in rows:
        counts[row[2]] = counts.get(row[2], 0) + 1
    print("wrote", args.file.name, len(rows), "rows", " ".join("%s=%d" % kv for kv in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
