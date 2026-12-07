# Proposed handoff between units 0060 and 0061

This is a review contract. Neither unit is registered by this experiment.

| Column in nexus.owner_canonical_project_thread | MariaDB type | Authority in 0061 |
| --- | --- | --- |
| thread_id | INT UNSIGNED | Existing visible, separate system thread with project_id IS NULL |
| project_id | BIGINT UNSIGNED | Existing project owned by the same person |
| owner_id | BIGINT UNSIGNED | Actual owner_thread.owner_id and project.owner_person_id |
| generation | BIGINT UNSIGNED | Immutable positive ID identifying this binding incarnation, never reused |
| scope_epoch | CHAR(36) CHARACTER SET ascii COLLATE ascii_bin | Exact current manager_pair_scope epoch rotated in the transaction changing the binding |

0059 has the scope epoch and project nomination, but no authoritative relationship declaring a system thread to be the project conversation. Unit 0060 can install an empty SQL SECURITY DEFINER, ALGORITHM=TEMPTABLE view using the typed columns in the regression and WHERE FALSE. New consumers depend only on this internal view. Give no direct SELECT or mutation privileges to the console or workers. Before initial 0060 adoption require this name to be absent in the known predecessor. A pre-existing object with unknown provenance must stop the migration. On repeat, rely on the registered unit digest. IF NOT EXISTS by itself is insufficient to validate a pre-existing object's origin.

0061 owns the underlying source and its lifecycle. Expose only current committed rows, at most one per thread, with every field required. Read membership, account generation, seat and owner visibility from the existing authorities. Use CREATE OR REPLACE VIEW as the last DDL step, after validated storage, writer and uniqueness constraints exist. View publication is MariaDB DDL with an implicit commit. Subsequent binding changes and epoch rotation need one InnoDB transaction. A literal project identifier as generation in the disposable fixture is only a typed test value. It is not a production generation allocator.

The dependency probe checks the shipped 0059 role, metadata, definer-view replacement, absence of new grants and real nomination/connection changes. It makes no claim about the future writer, actual 0061 registration, HTTP session isolation or delivery of an export. On downgrade below 0061, close admission and restore the defined empty source before removing its backing objects. Never reuse a retired generation or scope epoch.
