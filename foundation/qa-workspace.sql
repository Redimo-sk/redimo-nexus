-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
-- Optional, separately provisioned on the same MariaDB server. No owner data or privileges.
CREATE DATABASE IF NOT EXISTS nexus_qa CHARACTER SET utf8mb4 COLLATE utf8mb4_bin;
USE nexus_qa;
CREATE TABLE IF NOT EXISTS enrollment (
  id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
  unix_uid INT UNSIGNED NOT NULL,
  username VARCHAR(31) CHARACTER SET ascii NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT FALSE
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS qa_consent (
  enrollment_id CHAR(36) CHARACTER SET ascii PRIMARY KEY REFERENCES enrollment(id),
  consent_seq BIGINT UNSIGNED NOT NULL DEFAULT 0,
  terms_hash CHAR(64) CHARACTER SET ascii,
  accepted BOOLEAN NOT NULL DEFAULT FALSE
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS qa_thread (
  id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  enrollment_id CHAR(36) CHARACTER SET ascii NOT NULL REFERENCES enrollment(id),
  title VARCHAR(160) NOT NULL,
  UNIQUE(enrollment_id,title), UNIQUE(enrollment_id,id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS recipient (
  id CHAR(36) CHARACTER SET ascii PRIMARY KEY,
  enrollment_id CHAR(36) CHARACTER SET ascii NOT NULL REFERENCES enrollment(id),
  provider ENUM('codex','grok') NOT NULL,
  display_name VARCHAR(80) NOT NULL,
  db_login VARCHAR(31) CHARACTER SET ascii NOT NULL UNIQUE,
  enabled BOOLEAN NOT NULL DEFAULT FALSE,
  ready_until DATETIME(6),
  UNIQUE(enrollment_id,provider), UNIQUE(enrollment_id,id,provider)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS qa_message (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  enrollment_id CHAR(36) CHARACTER SET ascii NOT NULL,
  thread_id INT UNSIGNED NOT NULL,
  request_id CHAR(36) CHARACTER SET ascii NOT NULL,
  body VARCHAR(45) CHARACTER SET ascii NOT NULL,
  provider ENUM('codex','grok') NOT NULL,
  recipient_id CHAR(36) CHARACTER SET ascii NOT NULL,
  submitted_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
  picked_up_at DATETIME(6), received_at DATETIME(6),
  receipt_id CHAR(36) CHARACTER SET ascii UNIQUE,
  UNIQUE(enrollment_id,request_id),
  FOREIGN KEY(enrollment_id,thread_id) REFERENCES qa_thread(enrollment_id,id),
  FOREIGN KEY(enrollment_id,recipient_id,provider) REFERENCES recipient(enrollment_id,id,provider),
  INDEX(recipient_id,received_at,id),
  CHECK (BINARY body REGEXP '^NEXUS-QA-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW ready_recipient AS
SELECT r.id,r.enrollment_id,r.provider,r.display_name FROM recipient r JOIN enrollment e ON e.id=r.enrollment_id
WHERE e.enabled=1 AND r.enabled=1 AND r.ready_until>UTC_TIMESTAMP(6);
DELIMITER //
CREATE OR REPLACE PROCEDURE qa_receiver_ready()
SQL SECURITY DEFINER
BEGIN
  UPDATE recipient r JOIN enrollment e ON e.id=r.enrollment_id
    SET r.ready_until=UTC_TIMESTAMP(6)+INTERVAL 60 SECOND
    WHERE BINARY r.db_login=BINARY SUBSTRING_INDEX(USER(),'@',1) AND e.enabled=1 AND r.enabled=1;
  IF ROW_COUNT() <> 1 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='qa_recipient_unavailable';
  END IF;
  SELECT r.id AS recipient_id,r.enrollment_id,r.provider FROM recipient r
    WHERE BINARY r.db_login=BINARY SUBSTRING_INDEX(USER(),'@',1) AND r.enabled=1;
END//
CREATE OR REPLACE PROCEDURE qa_pickup()
SQL SECURITY DEFINER
BEGIN
  DECLARE selected_id BIGINT UNSIGNED DEFAULT NULL;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
  START TRANSACTION;
  SELECT m.id INTO selected_id FROM qa_message m JOIN recipient r ON r.id=m.recipient_id
    JOIN enrollment e ON e.id=m.enrollment_id
    WHERE BINARY r.db_login=BINARY SUBSTRING_INDEX(USER(),'@',1) AND r.enabled=1 AND e.enabled=1
      AND r.ready_until>UTC_TIMESTAMP(6) AND m.received_at IS NULL
    ORDER BY m.id LIMIT 1 FOR UPDATE;
  UPDATE qa_message SET picked_up_at=COALESCE(picked_up_at,UTC_TIMESTAMP(6)) WHERE id=selected_id;
  SELECT enrollment_id,thread_id,id AS message_id,request_id,provider,recipient_id,body FROM qa_message WHERE id=selected_id;
  COMMIT;
END//
CREATE OR REPLACE PROCEDURE qa_received(IN req CHAR(36), IN target CHAR(36), IN receipt CHAR(36))
SQL SECURITY DEFINER
BEGIN
  DECLARE selected_id BIGINT UNSIGNED DEFAULT NULL;
  DECLARE existing CHAR(36) DEFAULT NULL;
  DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
  START TRANSACTION;
  SELECT m.id,m.receipt_id INTO selected_id,existing FROM qa_message m JOIN recipient r ON r.id=m.recipient_id
    JOIN enrollment e ON e.id=m.enrollment_id
    WHERE BINARY r.db_login=BINARY SUBSTRING_INDEX(USER(),'@',1) AND r.enabled=1 AND e.enabled=1
      AND m.request_id=req AND r.id=target AND m.picked_up_at IS NOT NULL FOR UPDATE;
  IF selected_id IS NULL OR receipt IS NULL OR BINARY receipt NOT REGEXP '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
     OR (existing IS NOT NULL AND BINARY existing<>BINARY receipt) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='qa_receipt_conflict';
  END IF;
  UPDATE qa_message SET received_at=COALESCE(received_at,UTC_TIMESTAMP(6)),receipt_id=receipt WHERE id=selected_id;
  SELECT request_id,recipient_id,receipt_id,received_at FROM qa_message WHERE id=selected_id;
  COMMIT;
END//
DELIMITER ;
CREATE ROLE IF NOT EXISTS nexus_qa_console;
CREATE ROLE IF NOT EXISTS nexus_qa_receiver;
GRANT SELECT ON nexus_qa.enrollment TO nexus_qa_console;
GRANT SELECT ON nexus_qa.qa_thread TO nexus_qa_console;
GRANT SELECT,UPDATE(terms_hash,consent_seq,accepted) ON nexus_qa.qa_consent TO nexus_qa_console;
GRANT SELECT ON nexus_qa.ready_recipient TO nexus_qa_console;
GRANT SELECT,INSERT(enrollment_id,thread_id,request_id,body,provider,recipient_id) ON nexus_qa.qa_message TO nexus_qa_console;
GRANT EXECUTE ON PROCEDURE nexus_qa.qa_receiver_ready TO nexus_qa_receiver;
GRANT EXECUTE ON PROCEDURE nexus_qa.qa_pickup TO nexus_qa_receiver;
GRANT EXECUTE ON PROCEDURE nexus_qa.qa_received TO nexus_qa_receiver;
