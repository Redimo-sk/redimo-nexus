-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Pending append-only task-book migration. Roll out after existing writers are quiescent.
-- A message reference grants workflow visibility only. Reviewed exports use their own consent path.
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE agent_task_inbox()
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL task_agent_identity(me,trust);
 SELECT t.id AS task_id,t.thread_id,IF(t.message_id IS NULL,t.title,NULL) AS title,t.state,t.priority,t.row_version,t.lease_epoch,t.lease_expires_at,t.due_at,
   IF(t.state='in_review','reviewer','worker') AS role
 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
 WHERE ((t.assigned_agent_id=me AND t.state IN ('assigned','notified','claimed','in_progress') AND task_recipient_allows(t.id,me))
    OR (t.state='in_review' AND (t.reviewer_agent_id=me OR (t.reviewer_agent_id IS NULL AND NOT (t.assigned_agent_id<=>me)))
        AND task_recipient_visible(t.id,me)))
 ORDER BY t.priority,t.id;
END//

CREATE OR REPLACE PROCEDURE agent_task_read(IN tid BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE me BIGINT UNSIGNED;
 DECLARE trust CHAR(2);
 CALL task_agent_identity(me,trust);
 IF NOT EXISTS (SELECT 1 FROM task t JOIN task_agent_scope s ON s.thread_id=t.thread_id AND s.agent_id=me
     WHERE t.id=tid AND (t.assigned_agent_id=me OR t.reviewer_agent_id=me OR t.state='in_review'))
    OR NOT IF((SELECT assigned_agent_id FROM task WHERE id=tid)<=>me,task_recipient_allows(tid,me),task_recipient_visible(tid,me)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
 SELECT t.id AS task_id,t.thread_id,IF(t.message_id IS NULL,t.title,NULL) AS title,
   IF(t.message_id IS NULL,t.description,NULL) AS description,NULL AS message_body,t.state,t.priority,t.row_version,
   t.lease_epoch,t.review_required,t.has_side_effects,IF(t.message_id IS NULL,t.evidence_ref,NULL) AS evidence_ref,t.due_at
 FROM task t WHERE t.id=tid;
END//

DELIMITER ;
