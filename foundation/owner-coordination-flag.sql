-- SPDX-License-Identifier: AGPL-3.0-only
-- Unit 0065: the owner console reads only the thread_id of the bound standalone system thread. No writer.
USE nexus;
CREATE OR REPLACE ALGORITHM=TEMPTABLE SQL SECURITY DEFINER VIEW owner_console_coordination_threads AS
 SELECT t.id AS thread_id
 FROM owner_canonical_project_thread b
 JOIN owner_thread t ON t.id=b.thread_id AND t.owner_id=b.owner_id AND t.project_id IS NULL
 JOIN owner_console_threads visible ON visible.id=t.id
 JOIN project p ON p.id=b.project_id AND p.owner_person_id=t.owner_id
 WHERE b.generation>0 AND CHAR_LENGTH(b.scope_epoch)=36
   AND (SELECT COUNT(*) FROM owner_canonical_project_thread other WHERE other.thread_id=t.id)=1;
GRANT SELECT ON nexus.owner_console_coordination_threads TO nexus_owner_console;
