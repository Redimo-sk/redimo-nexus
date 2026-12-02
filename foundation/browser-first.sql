-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS browser_first_install(
 singleton TINYINT PRIMARY KEY CHECK(singleton=1), created_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6),
 consumed_at DATETIME(6) NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS browser_first_approval(
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 instance_id CHAR(36) CHARACTER SET ascii NOT NULL REFERENCES risk_owner_install(instance_id),
 principal VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 challenge_digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 issuer_loginuid BIGINT UNSIGNED NULL,
 approved_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6), expires_at DATETIME(6) NOT NULL,
 consumed_at DATETIME(6) NULL, INDEX(instance_id,expires_at)
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW browser_first_open AS
SELECT b.instance_id,b.principal FROM risk_console_binding b JOIN browser_first_install f ON f.singleton=1
 WHERE f.consumed_at IS NULL AND f.created_at > UTC_TIMESTAMP(6)-INTERVAL 1 DAY
 AND NOT EXISTS(SELECT 1 FROM risk_owner_decision d WHERE d.instance_id=b.instance_id);
CREATE OR REPLACE SQL SECURITY DEFINER VIEW browser_first_approved AS
SELECT a.request_id,a.principal,a.fingerprint,a.challenge_digest FROM browser_first_approval a
 JOIN browser_first_open f ON f.instance_id=a.instance_id AND BINARY f.principal=BINARY a.principal
 WHERE a.consumed_at IS NULL AND a.expires_at>UTC_TIMESTAMP(6);
GRANT SELECT ON nexus.browser_first_open TO nexus_owner_console;
GRANT SELECT ON nexus.browser_first_approved TO nexus_owner_console;

DELIMITER //
CREATE OR REPLACE PROCEDURE browser_first_consume(IN rid CHAR(36),IN fp CHAR(64),IN ch CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE iid CHAR(36);
 DECLARE actor VARCHAR(255);
 DECLARE used_at DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 -- Same lock as risk_owner_decide: a prior acceptance OR refusal cancels bootstrap.
 SELECT instance_id,principal INTO iid,actor FROM risk_owner_install WHERE singleton=1 FOR UPDATE;
 SELECT consumed_at INTO used_at FROM browser_first_install WHERE singleton=1 FOR UPDATE;
 IF iid IS NULL OR used_at IS NOT NULL OR NOT EXISTS(SELECT 1 FROM browser_first_open WHERE instance_id=iid)
 OR NOT EXISTS(SELECT 1 FROM browser_first_approved WHERE BINARY request_id=BINARY rid
 AND BINARY fingerprint=BINARY fp AND BINARY challenge_digest=BINARY ch AND BINARY principal=BINARY actor) THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='first_device_closed';
 END IF;
 UPDATE browser_first_approval SET consumed_at=UTC_TIMESTAMP(6) WHERE request_id=rid;
 UPDATE browser_first_install SET consumed_at=UTC_TIMESTAMP(6) WHERE singleton=1;
 COMMIT;
 SELECT actor AS principal;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.browser_first_consume TO nexus_owner_console;

-- Personal browser re-entry v1. Only public SPKI fingerprints are retained.
CREATE TABLE IF NOT EXISTS browser_owner_device (
 instance_id CHAR(36) CHARACTER SET ascii NOT NULL REFERENCES risk_owner_install(instance_id),
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 principal VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 tls_digest CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 expires_at DATETIME(6) NOT NULL,
 PRIMARY KEY(instance_id,fingerprint)
) ENGINE=InnoDB;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW browser_owner_device_current AS
SELECT d.instance_id,d.principal,d.fingerprint,d.tls_digest FROM browser_owner_device d
JOIN risk_console_binding b ON b.instance_id=d.instance_id AND b.owner_id=d.owner_id AND b.principal=d.principal
WHERE d.expires_at>UTC_TIMESTAMP(6);
GRANT SELECT ON nexus.browser_owner_device_current TO nexus_owner_console;
DELIMITER //
CREATE OR REPLACE PROCEDURE browser_owner_device_remember(IN inst CHAR(36),IN actor VARCHAR(255),
 IN fp CHAR(64),IN tls CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE person_id BIGINT UNSIGNED;
 SELECT owner_id INTO person_id FROM risk_console_binding WHERE instance_id=inst AND BINARY principal=BINARY actor;
 IF person_id IS NULL OR fp NOT REGEXP BINARY '^[0-9a-f]{64}$' OR tls NOT REGEXP BINARY '^[0-9a-f]{64}$' THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='device_not_allowed'; END IF;
 DELETE FROM browser_owner_device WHERE instance_id=inst AND expires_at<=UTC_TIMESTAMP(6);
 IF (SELECT COUNT(*) FROM browser_owner_device WHERE instance_id=inst)>=12 THEN
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='device_capacity'; END IF;
 INSERT INTO browser_owner_device VALUES(inst,person_id,actor,fp,tls,UTC_TIMESTAMP(6)+INTERVAL 8 HOUR);
END//
CREATE OR REPLACE PROCEDURE browser_owner_device_forget(IN actor VARCHAR(255), IN fp CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DELETE d FROM browser_owner_device d JOIN risk_console_binding b ON b.instance_id=d.instance_id
 WHERE BINARY b.principal=BINARY actor AND (fp IS NULL OR BINARY d.fingerprint=BINARY fp);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.browser_owner_device_remember TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.browser_owner_device_forget TO nexus_owner_console;
