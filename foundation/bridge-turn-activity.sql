-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Unit 0069: the "working" mark of one acknowledged addressed message (dots in the owner console).
-- Writer: only the launcher that owns the provider process, through foundation/bridge_turn_activity.py,
-- and only while the provider actually works on a message this process acknowledged. It holds a MariaDB
-- user lock on its own connection of the existing nexus-bridge-registrar login and renews it once per
-- 30 s bucket of the DB clock. GET_LOCK needs no privilege, so this unit adds no table, writer, login,
-- role or grant, and bridge_minimal_principal stays unchanged.
-- The mark is shown only when all of this holds:
--  * the lock for this session, connection, message and one of the last three buckets (at most 90 s
--    without renewal) is held by a local nexus-bridge-registrar connection; any other holder is ignored;
--  * the delivery is acknowledged, unanswered, not revoked and unexpired;
--  * the work session is open and unexpired, its worker peer still holds its lock, and the connection
--    is the selected one of the same agent, generation and active seat.
-- Opening a connection, read, delivery and ACK never take the lock. Revocation, expiry, the answer,
-- the end of the session, the worker or the launcher clear the mark without any write.
USE nexus;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW bridge_turn_activity AS
SELECT DISTINCT d.session_id,g.connection_id,d.message_id,s.provider_id
FROM bridge_manual_delivery d
JOIN bridge_work_session g ON g.session_id=d.session_id
JOIN bridge_live_peer peer ON peer.session_id=g.session_id
JOIN readiness_selected sel ON sel.agent_id=g.agent_id AND sel.connection_id=g.connection_id
JOIN readiness_connection c ON c.connection_id=g.connection_id AND c.agent_id=g.agent_id AND c.generation=g.generation
JOIN seat s ON s.id=c.seat_id AND s.is_active AND s.status='active'
JOIN (SELECT 0 AS age UNION ALL SELECT 1 UNION ALL SELECT 2) k
JOIN information_schema.PROCESSLIST holder
 ON holder.ID=IS_USED_LOCK(CONCAT('nexus.turn.',LEFT(SHA2(CONCAT_WS('/','turn-v1',CAST(d.session_id AS CHAR),
      g.connection_id,d.message_id,FLOOR(UNIX_TIMESTAMP(SYSDATE(6))/30)-k.age),256),48)))
 AND BINARY holder.USER='nexus-bridge-registrar' AND holder.HOST='localhost'
WHERE d.acknowledged_at IS NOT NULL AND d.answered_at IS NULL AND d.revoked_at IS NULL AND d.valid_until>task_now()
 AND g.ended_at IS NULL AND g.valid_until>task_now()
 AND IS_USED_LOCK(CONCAT('nexus.bridge.',CAST(peer.peer_incarnation AS CHAR)))=peer.peer_connection_id;

-- Unit 0068's console view with the mark of its current delivery. The console's existing SELECT on
-- owner_bridge_state stays; bridge_turn_activity itself has no grant.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_bridge_state AS
SELECT m.thread_id AS thread,m.id AS message,p.provider_key AS provider,x.connection_id,
 CASE WHEN x.answered_at IS NOT NULL THEN 'answered'
      WHEN x.failure IS NOT NULL THEN 'failed'
      WHEN x.acknowledged_at IS NOT NULL THEN 'received'
      WHEN x.offered_at IS NOT NULL THEN 'delivered'
      ELSE 'stored' END AS state,
 x.failure AS reason,m.submitted_at AS stored_at,x.offered_at AS delivered_at,
 x.acknowledged_at AS received_at,x.answered_at,
 (x.acknowledged_at IS NOT NULL AND x.answered_at IS NULL AND x.failure IS NULL AND EXISTS(
   SELECT 1 FROM bridge_turn_activity a WHERE a.session_id=x.session_id AND a.message_id=m.id
    AND a.provider_id=r.provider_id AND a.connection_id=x.connection_id)) AS working
FROM owner_console_messages m
JOIN owner_message_recipient r ON r.message_id=m.id
JOIN provider p ON p.id=r.provider_id
LEFT JOIN (
 SELECT d.session_id,d.message_id,s.provider_id,g.connection_id,d.offered_at,d.acknowledged_at,d.answered_at,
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
