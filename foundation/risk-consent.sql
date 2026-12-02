-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS risk_owner_install (
 singleton TINYINT PRIMARY KEY CHECK(singleton=1), instance_id CHAR(36) CHARACTER SET ascii NOT NULL UNIQUE,
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 principal VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS risk_owner_terms (
 digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 statement_text TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS risk_owner_decision (
 seq BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 instance_id CHAR(36) CHARACTER SET ascii NOT NULL REFERENCES risk_owner_install(instance_id),
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES risk_owner_terms(digest),
 accepted TINYINT NOT NULL CHECK(accepted IN (0,1)), decided_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 INDEX latest_decision(instance_id,owner_id,seq)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW risk_console_binding AS
SELECT b.instance_id,b.owner_id,b.principal FROM risk_owner_install b JOIN person p ON p.id=b.owner_id
JOIN owner_thread t ON t.owner_id=p.id AND t.thread_key='first'
WHERE b.singleton=1 AND p.is_active=1 AND p.kind='owner';
CREATE OR REPLACE SQL SECURITY DEFINER VIEW risk_console_latest AS
SELECT d.seq,d.digest,d.accepted,b.principal FROM risk_owner_decision d
JOIN risk_console_binding b ON b.instance_id=d.instance_id AND b.owner_id=d.owner_id
WHERE d.seq=(SELECT MAX(x.seq) FROM risk_owner_decision x WHERE x.instance_id=d.instance_id AND x.owner_id=d.owner_id);
GRANT SELECT ON nexus.risk_console_binding TO nexus_owner_console;
GRANT SELECT ON nexus.risk_console_latest TO nexus_owner_console;

DELIMITER //
CREATE OR REPLACE PROCEDURE risk_owner_decide(IN actor_in VARCHAR(255), IN sha_in CHAR(64),
 IN text_in TEXT CHARACTER SET utf8mb4, IN choice_in TINYINT, IN expected_seq BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE iid CHAR(36);
 DECLARE person_id BIGINT UNSIGNED;
 DECLARE actor VARCHAR(255);
 DECLARE prior BIGINT UNSIGNED;
 DECLARE previous_sha CHAR(64);
 DECLARE previous_choice TINYINT;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT instance_id,owner_id,principal INTO iid,person_id,actor FROM risk_owner_install WHERE singleton=1 FOR UPDATE;
 IF iid IS NULL OR NOT(BINARY actor <=> BINARY actor_in) OR NOT EXISTS(
  SELECT 1 FROM risk_console_binding WHERE instance_id=iid) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='risk_owner_required';
 END IF;
 IF choice_in IS NULL OR choice_in NOT IN (0,1) OR expected_seq IS NULL OR text_in IS NULL OR CHAR_LENGTH(text_in)=0
  OR NOT(BINARY SHA2(text_in,256) <=> BINARY sha_in) THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='risk_invalid';
 END IF;
 SELECT COALESCE(MAX(seq),0) INTO prior FROM risk_owner_decision WHERE instance_id=iid AND owner_id=person_id;
 IF prior>0 THEN
  SELECT digest,accepted INTO previous_sha,previous_choice FROM risk_owner_decision WHERE seq=prior;
 END IF;
 IF prior=0 OR NOT(BINARY previous_sha <=> BINARY sha_in) OR previous_choice<>choice_in THEN
  IF prior<>expected_seq THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='risk_stale'; END IF;
  INSERT INTO risk_owner_terms(digest,statement_text) VALUES(sha_in,text_in) ON DUPLICATE KEY UPDATE digest=digest;
  INSERT INTO risk_owner_decision(instance_id,owner_id,digest,accepted) VALUES(iid,person_id,sha_in,choice_in);
 END IF;
 COMMIT;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.risk_owner_decide TO nexus_owner_console;
