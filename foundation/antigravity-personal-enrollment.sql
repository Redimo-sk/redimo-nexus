-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
USE nexus;
CREATE TABLE IF NOT EXISTS antigravity_personal_enrollment (
 owner_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 unix_uid INT UNSIGNED NOT NULL CHECK(unix_uid BETWEEN 1000 AND 4294967294),
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 generation CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL PRIMARY KEY,
 profile_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 instance_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 login_request CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 attempt CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 logout_request CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 logout_attempt CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 signed_out_at DATETIME(6) NULL,
 account_ref CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 receipt_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL UNIQUE,
 enrolled_at DATETIME(6) NOT NULL, activated_at DATETIME(6) NULL, withdrawn_at DATETIME(6) NULL,
 UNIQUE KEY agy_enroll_once(owner_id,unix_uid,request_id)
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS antigravity_personal_history (
 event_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
 generation CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL REFERENCES antigravity_personal_enrollment(generation),
 event_kind ENUM('activated','signed_out','withdrawn') NOT NULL,
 account_ref CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
 recorded_at DATETIME(6) NOT NULL,
 KEY agy_history(generation,event_id)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_antigravity_profile(IN op VARCHAR(16),IN u BIGINT UNSIGNED,
 IN g CHAR(36),IN req CHAR(36),IN prof CHAR(36),IN att CHAR(36),IN receipt CHAR(36),IN acct CHAR(36),IN inst CHAR(36))
SQL SECURITY DEFINER
BEGIN
 DECLARE own BIGINT UNSIGNED; DECLARE which_g CHAR(36) CHARACTER SET ascii COLLATE ascii_bin;
 DECLARE affected INT DEFAULT 0;
 DECLARE pat VARCHAR(120) DEFAULT '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT id INTO own FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 IF own IS NULL OR u IS NULL OR u NOT BETWEEN 1000 AND 4294967294 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='personal_scope_required';
 END IF;
 IF (inst IS NOT NULL AND BINARY inst NOT REGEXP pat) OR (acct IS NOT NULL AND BINARY acct NOT REGEXP pat) OR (g IS NOT NULL AND BINARY g NOT REGEXP pat) OR (req IS NOT NULL AND BINARY req NOT REGEXP pat)
 OR (prof IS NOT NULL AND BINARY prof NOT REGEXP pat) OR (att IS NOT NULL AND BINARY att NOT REGEXP pat)
 OR (receipt IS NOT NULL AND BINARY receipt NOT REGEXP pat) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_profile_reference';
 END IF;
 IF BINARY op='enroll' AND req IS NOT NULL AND g IS NULL THEN
   SELECT generation INTO which_g FROM antigravity_personal_enrollment
    WHERE owner_id=own AND unix_uid=u AND request_id=req;
   IF which_g IS NULL THEN
     SET which_g=UUID();
     INSERT INTO antigravity_personal_enrollment(owner_id,unix_uid,request_id,generation,profile_id,connection_id,enrolled_at)
       VALUES(own,u,req,which_g,UUID(),UUID(),UTC_TIMESTAMP(6));
   END IF;
 ELSEIF BINARY op='list' AND g IS NULL THEN SET which_g=NULL;
 ELSEIF BINARY op IN ('status','begin_login','begin_logout','finish_logout','activate','withdraw') AND g IS NOT NULL THEN
   SET which_g=g;
   IF BINARY op='begin_login' AND req IS NOT NULL AND inst IS NOT NULL THEN
     UPDATE antigravity_personal_enrollment SET login_request=req,attempt=UUID(),instance_id=inst
       WHERE owner_id=own AND unix_uid=u AND generation=g AND withdrawn_at IS NULL AND activated_at IS NULL
       AND login_request IS NULL AND (instance_id IS NULL OR instance_id=inst);
   ELSEIF BINARY op='begin_logout' AND req IS NOT NULL AND inst IS NOT NULL THEN
     UPDATE antigravity_personal_enrollment SET logout_request=req,logout_attempt=UUID()
       WHERE owner_id=own AND unix_uid=u AND generation=g AND withdrawn_at IS NULL
         AND activated_at IS NOT NULL AND logout_attempt IS NULL AND instance_id=inst;
   ELSEIF BINARY op='finish_logout' AND att IS NOT NULL AND prof IS NOT NULL THEN
     UPDATE antigravity_personal_enrollment SET activated_at=NULL,receipt_id=NULL,attempt=NULL,login_request=NULL,
         signed_out_at=UTC_TIMESTAMP(6),logout_attempt=NULL
       WHERE owner_id=own AND unix_uid=u AND generation=g AND profile_id=prof
         AND withdrawn_at IS NULL AND logout_attempt=att AND instance_id=inst;
     SET affected=ROW_COUNT();
   ELSEIF BINARY op='activate' AND prof IS NOT NULL AND att IS NOT NULL AND receipt IS NOT NULL AND acct IS NOT NULL AND inst IS NOT NULL THEN
     UPDATE antigravity_personal_enrollment
       SET activated_at=UTC_TIMESTAMP(6),receipt_id=receipt,account_ref=acct,attempt=NULL,signed_out_at=NULL,logout_request=NULL
       WHERE owner_id=own AND unix_uid=u AND generation=g AND profile_id=prof
         AND attempt=att AND instance_id=inst AND activated_at IS NULL AND withdrawn_at IS NULL;
     SET affected=ROW_COUNT();
   ELSEIF BINARY op='withdraw' THEN
     UPDATE antigravity_personal_enrollment SET withdrawn_at=COALESCE(withdrawn_at,UTC_TIMESTAMP(6)),attempt=NULL,logout_attempt=NULL
       WHERE owner_id=own AND unix_uid=u AND generation=g AND withdrawn_at IS NULL;
     SET affected=ROW_COUNT();
   ELSEIF BINARY op<>'status' THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_profile_operation';
   END IF;
 ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_profile_operation';
 END IF;
 IF affected=1 AND BINARY op IN ('activate','finish_logout','withdraw') THEN
   INSERT INTO antigravity_personal_history(generation,event_kind,account_ref,recorded_at)
    SELECT generation,CASE op WHEN 'activate' THEN 'activated' WHEN 'finish_logout' THEN 'signed_out' ELSE 'withdrawn' END,
      account_ref,UTC_TIMESTAMP(6) FROM antigravity_personal_enrollment WHERE generation=which_g AND owner_id=own AND unix_uid=u;
 END IF;
 SELECT instance_id,generation,profile_id,connection_id,login_request,attempt,logout_request,logout_attempt,signed_out_at,receipt_id,account_ref,enrolled_at,
        activated_at,withdrawn_at,affected AS activation_won
 FROM antigravity_personal_enrollment WHERE owner_id=own AND unix_uid=u
   AND (BINARY op='list' OR generation=which_g) ORDER BY enrolled_at,generation;
 COMMIT;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_antigravity_profile TO nexus_owner_console;

-- The shared migrator records its allocated ID as running before sourcing the unit.
-- Using that ID keeps evidence tied to the actual release order without reserving a number here.
INSERT INTO data_class(table_name,column_name,class,retention_profile,purpose,unit_id)
SELECT d.tab,'','T3','while_active',d.why,
       (SELECT unit_id FROM schema_migration WHERE file_name='antigravity-personal-enrollment.sql'
        AND state IN ('running','applied','adopted'))
FROM (SELECT 'antigravity_personal_enrollment' AS tab,'local personal profile and grant lifecycle' AS why
      UNION ALL SELECT 'antigravity_personal_history','local historical account binding evidence') d
WHERE NOT EXISTS(SELECT 1 FROM data_class c WHERE c.table_name=d.tab AND c.column_name='');
