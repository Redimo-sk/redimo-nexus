-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Local single-owner notification agenda and scoped module ingress.
-- Integration contract for an installed module (e.g. Redimo ID):
-- DBA provisions its dedicated local OS + MariaDB unix_socket account and
-- inserts (module_key, exact USER() login_identity) into notification_publisher.
-- Grant nexus_notification_publisher and set it as that account's default role.
-- Its connector calls notification_publish(type, source_entity_id, revision,
-- severity, status, title, body, href). A remote service needs an authenticated
-- connector on the DB host. No remote DB grant or network listener is installed.
-- Each module maintains its own durable monotonic revision per (type, entity).
-- An exact replay is idempotent, older events cannot reopen a resolved issue.
-- A newer changed active issue becomes unread. Owner read never resolves it.
-- Notification text is shown to the sole owner. Send only owner-visible text.
-- The optional topology observer alone receives EXECUTE on
-- notification_topology_verified and the reserved nexus-topology binding.
-- It reports the count of verified independent nodes with live membership and
-- replication after checks pass, and supplies a durable evidence reference.
-- A planned node, a configured count or a heartbeat alone is insufficient.
USE nexus;
CREATE TABLE IF NOT EXISTS notification_publisher (
    module_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    login_identity VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL UNIQUE
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS owner_notification (
    id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
    module_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    notification_type VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    source_entity_id VARCHAR(160) COLLATE utf8mb4_bin NOT NULL,
    source_revision BIGINT UNSIGNED NOT NULL,
    revision BIGINT UNSIGNED NOT NULL DEFAULT 1,
    severity ENUM('info','warning','critical') NOT NULL,
    status ENUM('active','resolved') NOT NULL,
    title VARCHAR(180) NOT NULL,
    body TEXT NOT NULL,
    href VARCHAR(32) CHARACTER SET ascii,
    read_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    changed_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    UNIQUE KEY notification_source(module_key,notification_type,source_entity_id),
    KEY notification_page(status,id)
) ENGINE=InnoDB;
INSERT INTO owner_notification
    (module_key,notification_type,source_entity_id,source_revision,severity,status,title,body,href)
VALUES ('nexus-topology','single-node','brain',0,'warning','active','Jeden uzol',
        'Pri výpadku tohto zariadenia sa práca zastaví.','/start')
ON DUPLICATE KEY UPDATE id=id;

DELIMITER //
-- Internal definer procedure. Only the two authenticated wrappers may call it.
CREATE OR REPLACE PROCEDURE notification_apply(IN src VARCHAR(64), IN typ VARCHAR(80), IN entity VARCHAR(160),
    IN sequence_no BIGINT UNSIGNED, IN level_in VARCHAR(12), IN state_in VARCHAR(12),
    IN title_in VARCHAR(180), IN body_in TEXT, IN link_in VARCHAR(32))
SQL SECURITY DEFINER
BEGIN
    DECLARE old_id BIGINT UNSIGNED;
    DECLARE old_seq BIGINT UNSIGNED;
    DECLARE same_content BOOLEAN;
    IF typ IS NULL OR BINARY typ NOT REGEXP '^[a-z][a-z0-9._-]{0,79}$'
       OR entity IS NULL OR CHAR_LENGTH(TRIM(entity))=0 OR BINARY entity<>BINARY TRIM(entity)
       OR sequence_no IS NULL OR sequence_no=0 OR title_in IS NULL OR CHAR_LENGTH(TRIM(title_in))=0
       OR body_in IS NULL OR CHAR_LENGTH(body_in)>4000 OR level_in IS NULL OR state_in IS NULL
       OR BINARY level_in NOT IN ('info','warning','critical') OR BINARY state_in NOT IN ('active','resolved')
       OR (link_in IS NOT NULL AND BINARY link_in NOT IN ('/start','#first-chat')) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_notification';
    END IF;
    SELECT id,source_revision, BINARY title=BINARY title_in AND BINARY body=BINARY body_in
           AND BINARY severity=BINARY level_in AND BINARY status=BINARY state_in AND (BINARY href <=> BINARY link_in)
    INTO old_id,old_seq,same_content FROM owner_notification
    WHERE module_key=src AND notification_type=typ AND source_entity_id=entity FOR UPDATE;
    IF old_id IS NULL THEN
        INSERT INTO owner_notification(module_key,notification_type,source_entity_id,source_revision,
               severity,status,title,body,href) VALUES(src,typ,entity,sequence_no,level_in,state_in,title_in,body_in,link_in);
    ELSEIF sequence_no=old_seq AND NOT same_content THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
    ELSEIF sequence_no>old_seq THEN
        UPDATE owner_notification SET source_revision=sequence_no,read_at=IF(same_content,read_at,NULL),
            revision=revision+IF(same_content,0,1),changed_at=IF(same_content,changed_at,UTC_TIMESTAMP(6)),
            severity=level_in,status=state_in,title=title_in,body=body_in,href=link_in WHERE id=old_id;
    END IF;
END//
CREATE OR REPLACE PROCEDURE notification_publish(IN typ VARCHAR(80), IN entity VARCHAR(160),
    IN sequence_no BIGINT UNSIGNED, IN level_in VARCHAR(12), IN state_in VARCHAR(12),
    IN title_in VARCHAR(180), IN body_in TEXT, IN link_in VARCHAR(32))
SQL SECURITY DEFINER
BEGIN
    DECLARE src VARCHAR(64);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT module_key INTO src FROM notification_publisher
      WHERE BINARY login_identity=BINARY USER() FOR UPDATE;
    IF src IS NULL OR src IN ('nexus-topology','nexus-migration','nexus-release') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='publisher_unregistered';
    END IF;
    CALL notification_apply(src,typ,entity,sequence_no,level_in,state_in,title_in,body_in,link_in);
    COMMIT;
END//
-- Provision only to the independently verified membership/replication observer.
-- Sequence comes from that observer's durable ordered stream.
CREATE OR REPLACE PROCEDURE notification_topology_verified(IN sequence_no BIGINT UNSIGNED,
    IN node_count INT UNSIGNED, IN evidence_in VARCHAR(160))
SQL SECURITY DEFINER
BEGIN
    DECLARE src VARCHAR(64);
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT module_key INTO src FROM notification_publisher
      WHERE BINARY login_identity=BINARY USER() FOR UPDATE;
    IF src IS NULL OR src<>'nexus-topology' OR node_count IS NULL OR node_count NOT BETWEEN 1 AND 3
       OR evidence_in IS NULL OR CHAR_LENGTH(TRIM(evidence_in))=0 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='topology_verification_required';
    END IF;
    CALL notification_apply(src,'single-node','brain',sequence_no,'warning',IF(node_count=1,'active','resolved'),
        'Jeden uzol','Pri výpadku tohto zariadenia sa práca zastaví.','/start');
    INSERT INTO notification_topology_evidence (source_revision,verified_nodes,proof_ref)
        VALUES (sequence_no,node_count,evidence_in)
        ON DUPLICATE KEY UPDATE source_revision=source_revision;
    IF NOT EXISTS (SELECT 1 FROM notification_topology_evidence WHERE source_revision=sequence_no
        AND verified_nodes=node_count AND BINARY proof_ref=BINARY evidence_in) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
    END IF;
    COMMIT;
END//
CREATE OR REPLACE PROCEDURE owner_read_notification(IN notification_id BIGINT UNSIGNED, IN shown_revision BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
    DECLARE current_revision BIGINT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT revision INTO current_revision FROM owner_notification WHERE id=notification_id FOR UPDATE;
    IF current_revision IS NULL OR shown_revision IS NULL OR current_revision<>shown_revision THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
    END IF;
    UPDATE owner_notification SET read_at=COALESCE(read_at,UTC_TIMESTAMP(6))
      WHERE id=notification_id AND revision=shown_revision;
    COMMIT;
END//
DELIMITER ;
CREATE TABLE IF NOT EXISTS notification_topology_evidence (
    source_revision BIGINT UNSIGNED PRIMARY KEY,
    verified_nodes INT UNSIGNED NOT NULL,
    proof_ref VARCHAR(160) NOT NULL
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_notifications AS
  SELECT id,module_key,notification_type,source_entity_id,revision,severity,status,title,body,href,
         read_at,created_at,changed_at FROM owner_notification;
CREATE ROLE IF NOT EXISTS nexus_notification_publisher;
GRANT EXECUTE ON PROCEDURE nexus.notification_publish TO nexus_notification_publisher;
GRANT SELECT ON nexus.owner_console_notifications TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_read_notification TO nexus_owner_console;

-- Installed producer. No prompt, response, account identity or credentials are copied.
DELIMITER //
CREATE OR REPLACE PROCEDURE notification_migration_event(IN provider_ref BIGINT UNSIGNED,
    IN attempt_num INT UNSIGNED, IN delivery_state VARCHAR(12))
SQL SECURITY DEFINER
BEGIN
    DECLARE slot_name VARCHAR(40);
    SELECT provider_key INTO slot_name FROM provider WHERE id=provider_ref;
    IF EXISTS (SELECT 1 FROM l0_provider_slot WHERE provider_id=provider_ref) THEN
        IF delivery_state='uncertain' AND NOT EXISTS (
            SELECT 1 FROM owner_migration_attempt WHERE provider_id=provider_ref
            AND attempt_no>attempt_num AND status='answered'
        ) THEN
            CALL notification_apply('nexus-migration','delivery-uncertain',slot_name,2*attempt_num,
               'warning','active','Nepotvrdený výsledok migračnej úlohy',
               'Skontroluj posledný pokus v prvom rozhovore. Opakovanie môže spotrebovať ďalší kredit.','#first-chat');
        ELSEIF delivery_state='answered' AND EXISTS (
            SELECT 1 FROM owner_notification WHERE module_key='nexus-migration'
              AND notification_type='delivery-uncertain' AND source_entity_id=slot_name
        ) THEN
            CALL notification_apply('nexus-migration','delivery-uncertain',slot_name,2*attempt_num+1,
               'warning','resolved','Nepotvrdený výsledok migračnej úlohy',
               'Agent odpovedal na migračnú úlohu. Výsledok je v prvom rozhovore.','#first-chat');
        END IF;
    END IF;
END//
CREATE OR REPLACE TRIGGER notify_migration_insert AFTER INSERT ON owner_migration_attempt FOR EACH ROW
BEGIN
    IF NEW.status IN ('uncertain','answered') THEN
        CALL notification_migration_event(NEW.provider_id,NEW.attempt_no,NEW.status);
    END IF;
END//
CREATE OR REPLACE TRIGGER notify_migration_update AFTER UPDATE ON owner_migration_attempt FOR EACH ROW
BEGIN
    IF NEW.status<>OLD.status AND NEW.status IN ('uncertain','answered') THEN
        CALL notification_migration_event(NEW.provider_id,NEW.attempt_no,NEW.status);
    END IF;
END//
CREATE OR REPLACE PROCEDURE owner_observe_unfinished_migration(IN observed_id CHAR(36), IN observed_run CHAR(36))
SQL SECURITY DEFINER
BEGIN
    DECLARE ref BIGINT UNSIGNED;
    DECLARE num INT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT provider_id,attempt_no INTO ref,num FROM owner_migration_attempt
      WHERE request_id=observed_id AND run_id=observed_run AND status='sending' FOR UPDATE;
    IF ref IS NOT NULL THEN CALL notification_migration_event(ref,num,'uncertain'); END IF;
    COMMIT;
END//
-- Reconcile already recorded real terminal outcomes during an upgrade.
BEGIN NOT ATOMIC
    DECLARE finished BOOL DEFAULT FALSE;
    DECLARE ref BIGINT UNSIGNED;
    DECLARE num INT UNSIGNED;
    DECLARE stored_state VARCHAR(12);
    DECLARE events CURSOR FOR SELECT provider_id,attempt_no,status FROM owner_migration_attempt
        WHERE status IN ('answered','uncertain') ORDER BY provider_id,attempt_no;
    DECLARE CONTINUE HANDLER FOR NOT FOUND SET finished=TRUE;
    OPEN events;
    scan: LOOP
        FETCH events INTO ref,num,stored_state;
        IF finished THEN LEAVE scan; END IF;
        CALL notification_migration_event(ref,num,stored_state);
    END LOOP;
    CLOSE events;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_observe_unfinished_migration TO nexus_owner_console;


-- Release observations are restricted to the local signature-verifying checker.
-- A check failure updates freshness only and preserves the last trusted release.
CREATE TABLE IF NOT EXISTS notification_release_state (
    channel ENUM('stable') NOT NULL PRIMARY KEY,
    check_state ENUM('never','verified','unconfigured','unavailable','invalid') NOT NULL DEFAULT 'never',
    checked_at DATETIME(6), verified_at DATETIME(6),
    installed_version VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin,
    available_version VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin,
    manifest_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
    update_available BOOLEAN, source_revision BIGINT UNSIGNED NOT NULL DEFAULT 0
) ENGINE=InnoDB;
INSERT INTO notification_release_state(channel) VALUES ('stable') ON DUPLICATE KEY UPDATE channel=channel;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_release AS
    SELECT check_state,checked_at,verified_at,installed_version,available_version,update_available
    FROM notification_release_state WHERE channel='stable';
GRANT SELECT ON nexus.owner_console_release TO nexus_owner_console;
DELIMITER //
CREATE OR REPLACE FUNCTION notification_release_rank(ver TEXT) RETURNS BIGINT UNSIGNED
DETERMINISTIC NO SQL
BEGIN
    IF ver IS NULL OR LENGTH(ver)>20 OR BINARY ver REGEXP '[^0-9.]'
       OR BINARY ver NOT REGEXP '^(0|[1-9][0-9]{0,5})[.](0|[1-9][0-9]{0,5})[.](0|[1-9][0-9]{0,5})$' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_release_version';
    END IF;
    RETURN CAST(SUBSTRING_INDEX(ver,'.',1) AS UNSIGNED)*1000000000000
         + CAST(SUBSTRING_INDEX(SUBSTRING_INDEX(ver,'.',2),'.',-1) AS UNSIGNED)*1000000
         + CAST(SUBSTRING_INDEX(ver,'.',-1) AS UNSIGNED);
END//
CREATE OR REPLACE PROCEDURE notification_release_verified(IN installed_in TEXT, IN available_in TEXT, IN digest_in TEXT)
SQL SECURITY DEFINER
BEGIN
    DECLARE prior_installed,prior_available VARCHAR(20);
    DECLARE prior_digest CHAR(64);
    DECLARE seq,old_revision,installed_rank,available_rank BIGINT UNSIGNED;
    DECLARE pending BOOLEAN;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    IF BINARY USER()<>BINARY 'nexus-update@localhost' OR digest_in IS NULL OR LENGTH(digest_in)<>64
       OR BINARY digest_in REGEXP '[^0-9a-f]' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_release_observation';
    END IF;
    SET installed_rank=notification_release_rank(installed_in),available_rank=notification_release_rank(available_in);
    SET pending=available_rank>installed_rank;
    START TRANSACTION;
    SELECT installed_version,available_version,manifest_sha256,source_revision
        INTO prior_installed,prior_available,prior_digest,seq
        FROM notification_release_state WHERE channel='stable' FOR UPDATE;
    IF prior_available IS NOT NULL AND (available_rank<notification_release_rank(prior_available)
       OR (available_in=prior_available AND BINARY digest_in<>BINARY prior_digest)) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='release_history_conflict';
    END IF;
    IF NOT (prior_installed <=> installed_in) OR NOT (prior_available <=> available_in) THEN
        SET seq=seq+1;
        SELECT MAX(revision) INTO old_revision FROM owner_notification
            WHERE module_key='nexus-release' AND notification_type='update-available' AND source_entity_id='core';
        IF pending OR old_revision IS NOT NULL THEN
            CALL notification_apply('nexus-release','update-available','core',seq,'info',
                IF(pending,'active','resolved'),
                IF(pending,'Je dostupná nová verzia jadra.','Overené vydanie je už nainštalované.'),'',NULL);
            -- Version details come from the verified state, separately from localized copy.
            -- A new target release becomes unread even while the preceding one was pending.
            UPDATE owner_notification SET revision=revision+1,changed_at=UTC_TIMESTAMP(6),
                read_at=IF(pending AND prior_available<>available_in,NULL,read_at)
                WHERE module_key='nexus-release' AND notification_type='update-available' AND source_entity_id='core'
                  AND revision=old_revision;
        END IF;
    END IF;
    UPDATE notification_release_state SET check_state='verified',checked_at=UTC_TIMESTAMP(6),verified_at=UTC_TIMESTAMP(6),
        installed_version=installed_in,available_version=available_in,manifest_sha256=digest_in,
        update_available=pending,source_revision=seq WHERE channel='stable';
    COMMIT;
END//
CREATE OR REPLACE PROCEDURE notification_release_check_status(IN outcome TEXT)
SQL SECURITY DEFINER
BEGIN
    IF BINARY USER()<>BINARY 'nexus-update@localhost' OR outcome IS NULL
       OR BINARY outcome NOT IN ('unconfigured','unavailable','invalid') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_release_check_state';
    END IF;
    UPDATE notification_release_state SET check_state=outcome,checked_at=UTC_TIMESTAMP(6) WHERE channel='stable';
END//
DELIMITER ;

