-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unit 0068: read-only delivery state of each owner message per recipient for the owner console.
-- stored    the message and its recipient exist; no delivery was offered yet
-- delivered the bridge offered the approved text to the recipient's worker (offered_at)
-- received  the worker acknowledged it (acknowledged_at)
-- answered  the reply was recorded (answered_at); final
-- failed    revoked, expired before an answer, or the work session ended or expired before an answer
-- One row per recipient. With several deliveries an answered one wins, otherwise the newest session.
-- No message text, reply, approval or digest. No writer, table, trigger, login or procedure grant;
-- only the existing owner console role may read the view.
USE nexus;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_bridge_state AS
SELECT m.thread_id AS thread,m.id AS message,p.provider_key AS provider,x.connection_id,
 CASE WHEN x.answered_at IS NOT NULL THEN 'answered'
      WHEN x.failure IS NOT NULL THEN 'failed'
      WHEN x.acknowledged_at IS NOT NULL THEN 'received'
      WHEN x.offered_at IS NOT NULL THEN 'delivered'
      ELSE 'stored' END AS state,
 x.failure AS reason,m.submitted_at AS stored_at,x.offered_at AS delivered_at,
 x.acknowledged_at AS received_at,x.answered_at
FROM owner_console_messages m
JOIN owner_message_recipient r ON r.message_id=m.id
JOIN provider p ON p.id=r.provider_id
LEFT JOIN (
 SELECT d.message_id,s.provider_id,g.connection_id,d.offered_at,d.acknowledged_at,d.answered_at,
  CASE WHEN d.answered_at IS NOT NULL THEN NULL
       WHEN d.revoked_at IS NOT NULL THEN 'revoked'
       WHEN d.valid_until<=task_now() THEN 'expired'
       WHEN g.ended_at IS NOT NULL OR g.valid_until<=task_now() THEN 'session_ended' END AS failure,
  ROW_NUMBER() OVER (PARTITION BY d.message_id,s.provider_id
   ORDER BY d.answered_at IS NULL,g.valid_until DESC,d.position_id DESC) AS pick
 FROM bridge_manual_delivery d
 JOIN bridge_work_session g ON g.session_id=d.session_id
 JOIN readiness_connection c ON c.connection_id=g.connection_id
 JOIN seat s ON s.id=c.seat_id
) x ON x.message_id=m.id AND x.provider_id=r.provider_id AND x.pick=1
WHERE m.draft_for IS NULL;
GRANT SELECT ON nexus.owner_bridge_state TO nexus_owner_console;
