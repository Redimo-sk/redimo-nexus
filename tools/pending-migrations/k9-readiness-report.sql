-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- K9 2001358/2001374, proposed unit 0096 (expand, rerunnable): readiness of a dedicated K9 API worker.
-- 1. Before any change the unit stops while a K9 account that is not removed still has an active binding on a
--    personal slot or seat of a local manager (the path of the previous broker). The slot procedures never take such
--    a binding over; its owner removes the account first. Nothing of this unit has run at that point.
-- 2. k9_request.action grows at its end by connect: the owner's explicit console action that binds a stored key.
-- 3. k9_work_api_rule: for every connection bound to a K9 account the api_allowed expression of owner_readiness_scope,
--    unchanged, so the broker admits paid work by the same rule the console shows.
-- 4. k9_readiness_report: the broker that created the binding reports one answer of the provider, received within
--    the last 120 s, for the current binding of a dedicated K9 slot or of an approved xAI target, after the owner's
--    key was verified on that binding. The server clock is the observation time. No window and no balance are
--    written. Every refusal reads k9_readiness_denied to the caller and the caller's transaction writes nothing.

USE nexus;

DELIMITER //
BEGIN NOT ATOMIC
    IF EXISTS (SELECT 1 FROM k9_account k
               JOIN k9_connection b ON b.account_id=k.account_id AND b.state='active' AND b.ended_at IS NULL
               JOIN readiness_connection c ON c.connection_id=b.connection_id
               WHERE k.state<>'removed'
                 AND (EXISTS (SELECT 1 FROM readiness_personal_slot ps WHERE ps.agent_id=c.agent_id OR ps.app_id=c.app_id)
                      OR EXISTS (SELECT 1 FROM readiness_personal_seat pt WHERE pt.seat_id=c.seat_id)))
    THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_existing_personal_api_binding';
    END IF;
END//
DELIMITER ;

DELIMITER //
BEGIN NOT ATOMIC
    DECLARE current_type TEXT;
    SELECT COLUMN_TYPE INTO current_type FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA='nexus' AND TABLE_NAME='k9_request' AND COLUMN_NAME='action';
    IF current_type='enum(''store'',''rotate'',''verify'',''remove'')' THEN
        ALTER TABLE k9_request MODIFY COLUMN action ENUM('store','rotate','verify','remove','connect') NOT NULL,
            ALGORITHM=INPLACE, LOCK=NONE;
    ELSEIF current_type IS NULL OR current_type<>'enum(''store'',''rotate'',''verify'',''remove'',''connect'')' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='unrecognized_k9_request_action';
    END IF;
END//
DELIMITER ;

-- The value of owner_readiness_scope.api_allowed (agent-readiness.sql) per bound K9 connection: the same conditions
-- on the same rows. provider_rule joins in the main block (LEFT JOIN on its primary key, at most one row), not in a
-- nested EXISTS, and the view merges: a locking read of this view (LOCK IN SHARE MODE, FOR UPDATE) reads and locks the
-- committed rows of readiness_connection, seat, provider and provider_rule, also after an earlier consistent read of
-- the same transaction (REPEATABLE READ), and a change of them waits for its commit (contract 2001341, freshness of
-- the decision). A plain read stays a snapshot: the K9 broker decides only by a locking read. The EXISTS on
-- k9_connection only names bound connections; such a row is never deleted.
CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW k9_work_api_rule AS
SELECT c.connection_id,IF(pr.id IS NULL,0,1) AS api_allowed
FROM readiness_connection c JOIN seat ON seat.id=c.seat_id JOIN provider p ON p.id=seat.provider_id
LEFT JOIN provider_rule pr ON pr.id=seat.allowed_rule_id AND pr.provider_id=p.id
 AND pr.product=seat.product AND pr.decision='allowed' AND pr.usage_mode='api_worker' AND pr.is_active=1
 AND pr.valid_from<=CURRENT_TIMESTAMP(3) AND (pr.valid_to IS NULL OR pr.valid_to>CURRENT_TIMESTAMP(3))
 AND pr.source_url IS NOT NULL AND pr.source_checked_at IS NOT NULL
WHERE EXISTS (SELECT 1 FROM k9_connection b WHERE b.connection_id=c.connection_id);

DELIMITER //
CREATE OR REPLACE PROCEDURE k9_readiness_report(
 IN cid CHAR(36) CHARACTER SET ascii COLLATE ascii_bin, IN acct CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 IN gen INT UNSIGNED, IN cgen BIGINT UNSIGNED, IN reply DATETIME(3))
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
    DECLARE observed, bound DATETIME(3);
    -- Refusals of this procedure and of readiness_put_report/readiness_check_reporter read the same to the broker.
    -- Other errors (deadlock, lock wait, interruption) pass unchanged; the broker rolls back in every case.
    DECLARE EXIT HANDLER FOR SQLSTATE '45000'
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_readiness_denied';
    IF @@autocommit AND NOT @@in_transaction THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_readiness_denied';
    END IF;
    -- The account row first, as every K9 writer locks it; then the binding of exactly this generation.
    SELECT b.bound_at INTO bound FROM k9_account k
    JOIN k9_connection b ON b.account_id=k.account_id AND b.account_generation=k.generation
     AND b.connection_id=cid AND b.state='active' AND b.ended_at IS NULL
    WHERE k.account_id=acct AND k.generation=gen AND k.state='ready' AND k.removed_at IS NULL
     AND k.verified_at IS NOT NULL AND k.verified_at>=b.bound_at
    FOR UPDATE;
    SET observed=UTC_TIMESTAMP(3);
    IF bound IS NULL OR cgen IS NULL OR reply IS NULL OR reply<bound OR reply>observed
       OR reply<observed-INTERVAL 120 SECOND
       OR NOT EXISTS (SELECT 1 FROM k9_work_scope w WHERE w.connection_id=cid AND w.account_id=acct
                      AND w.account_generation=gen AND w.connection_generation=cgen AND w.binding_state='active'
                      AND w.is_current=1 AND w.is_active=1 AND w.access_mode='api')
       OR NOT (EXISTS (SELECT 1 FROM k9_api_slot_current s WHERE s.connection_id=cid AND s.account_id=acct
                       AND s.account_generation=gen AND s.connection_generation=cgen)
               OR EXISTS (SELECT 1 FROM k9_xai_slot_current x WHERE x.connection_id=cid AND x.account_id=acct
                          AND x.account_generation=gen AND x.connection_generation=cgen))
    THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='k9_readiness_denied';
    END IF;
    -- Reporter of the connection, observed >= its bound_at, reply within [bound_at, observed], measured_at rising.
    CALL readiness_put_report(cid, observed, 1, 'ready', 'official_api', NULL, reply);
    UPDATE app_client app JOIN readiness_connection c ON c.app_id=app.id
    SET app.auth_state='signed_in', app.signed_in_seat_id=c.seat_id, app.last_reported_at=observed
    WHERE c.connection_id=cid;
END//
DELIMITER ;

GRANT EXECUTE ON PROCEDURE nexus.k9_readiness_report TO nexus_k9;
GRANT SELECT ON nexus.k9_work_api_rule TO nexus_k9;
