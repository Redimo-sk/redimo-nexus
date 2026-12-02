-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS attachment_reader_request(
    id CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
    attachment_id BIGINT UNSIGNED NOT NULL REFERENCES owner_message_upload(id),
    specification VARCHAR(1000) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    decision ENUM('pending','approved','declined') NOT NULL DEFAULT 'pending',
    created_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
    decided_at DATETIME(6)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_reader_request(IN attachment BIGINT UNSIGNED,IN ticket VARCHAR(65),
    IN proposal TEXT,IN desired VARCHAR(16))
SQL SECURITY DEFINER
BEGIN
    DECLARE actual VARCHAR(16);
    DECLARE stored_spec TEXT;
    DECLARE upload BIGINT UNSIGNED;
    DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
    START TRANSACTION;
    SELECT id INTO upload FROM owner_console_uploads WHERE id=attachment FOR UPDATE;
    IF upload IS NULL OR BINARY ticket NOT REGEXP '^[0-9a-f]{64}$' OR JSON_VALID(proposal)<>1
       OR LENGTH(proposal)>1000 OR BINARY desired NOT IN ('pending','approved','declined') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
    END IF;
    IF BINARY desired='pending' THEN
        INSERT INTO attachment_reader_request(id,attachment_id,specification) VALUES(ticket,attachment,proposal)
            ON DUPLICATE KEY UPDATE id=id;
    END IF;
    SELECT decision,specification INTO actual,stored_spec FROM attachment_reader_request
        WHERE id=ticket AND attachment_id=attachment FOR UPDATE;
    IF actual IS NOT NULL AND BINARY stored_spec=BINARY proposal AND
       (desired='pending' OR actual='pending' OR actual=desired) THEN
        IF desired<>'pending' AND actual='pending' THEN
            UPDATE attachment_reader_request SET decision=desired,decided_at=UTC_TIMESTAMP(6) WHERE id=ticket;
            SET actual=desired;
        END IF;
        SELECT actual AS decision;
    ELSE
        SELECT NULL AS decision WHERE FALSE;
    END IF;
    COMMIT;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_reader_request TO nexus_owner_console;
