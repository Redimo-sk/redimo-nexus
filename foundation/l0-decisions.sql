-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- L0+ manager voting and owner decisions. Run after m3-task-ledger.sql.
-- The manager register stays in owner_setup_members, owner_manager_identity and agent.
-- Every rule is evaluated here, by the definer procedures, which are the only writers.
-- Schema migration unit (expand, "allow": ["blocking trigger"]): its refusing triggers only
-- protect the immutability of the new tables this unit creates; no existing table is changed.
USE nexus;

-- Provider to model family for registered managers whose agent row says 'other'.
-- Hosts of third-party models stay unmapped: an unknown family never counts as "different".
CREATE TABLE IF NOT EXISTS l0_provider_family (
 provider_key VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 model_family ENUM('anthropic','openai','xai','mistral','moonshot','alibaba','meta','google','microsoft','deepseek','typesafe','other') NOT NULL
) ENGINE=InnoDB;
INSERT INTO l0_provider_family VALUES ('claude','anthropic'),('codex','openai'),('grok','xai'),('mistral','mistral'),
 ('kimi','moonshot'),('qwen','alibaba'),('meta','meta'),('deepseek','deepseek')
 ON DUPLICATE KEY UPDATE model_family=model_family;

-- Administrative binding of a local SQL login to one registered manager agent.
-- The installer provisions no voter; a manager can only ever act as its own login.
CREATE TABLE IF NOT EXISTS l0_decision_voter (
 login_name VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
 agent_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES agent(id),
 CHECK (login_name REGEXP '^[a-zA-Z0-9_-]+$')
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_proposal (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 idempotency_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 kind ENUM('routine','serious','outage_fix','data_loss_restore','owner_personal') CHARACTER SET ascii NOT NULL,
 production BOOLEAN NOT NULL,
 summary VARCHAR(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
 author_login VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 author_agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 author_provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 author_family VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 deadline_at DATETIME(6) NOT NULL,
 state ENUM('open','approved','rejected','escalated','owner_decided','executing','executed','verified','failed','cancelled') CHARACTER SET ascii NOT NULL,
 escalation_reason VARCHAR(24) CHARACTER SET ascii NULL,
 electorate_size TINYINT UNSIGNED NOT NULL CHECK (electorate_size BETWEEN 1 AND 3),
 current_version INT UNSIGNED NOT NULL,
 current_fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 approved_version INT UNSIGNED NULL,
 row_version BIGINT UNSIGNED NOT NULL DEFAULT 1,
 last_action VARCHAR(24) CHARACTER SET ascii NOT NULL,
 last_detail CHAR(64) CHARACTER SET ascii NULL,
 created_at DATETIME(6) NOT NULL
) ENGINE=InnoDB;

-- Immutable. A change of content always creates the next version.
CREATE TABLE IF NOT EXISTS l0_proposal_version (
 proposal_id BIGINT UNSIGNED NOT NULL REFERENCES l0_proposal(id),
 version_no INT UNSIGNED NOT NULL,
 content MEDIUMTEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 created_by VARCHAR(160) CHARACTER SET ascii NOT NULL,
 created_at DATETIME(6) NOT NULL,
 PRIMARY KEY (proposal_id,version_no)
) ENGINE=InnoDB;

-- The managers registered when the proposal was created decide it.
CREATE TABLE IF NOT EXISTS l0_proposal_elector (
 proposal_id BIGINT UNSIGNED NOT NULL REFERENCES l0_proposal(id),
 provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 agent_id BIGINT UNSIGNED NULL REFERENCES agent(id),
 model_family VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 PRIMARY KEY (proposal_id,provider_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_vote (
 proposal_id BIGINT UNSIGNED NOT NULL REFERENCES l0_proposal(id),
 version_no INT UNSIGNED NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 voter_provider_id BIGINT UNSIGNED NOT NULL REFERENCES provider(id),
 voter_agent_id BIGINT UNSIGNED NOT NULL REFERENCES agent(id),
 voter_login VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 voter_family VARCHAR(16) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 choice ENUM('approve','reject','abstain') CHARACTER SET ascii NOT NULL,
 reason VARCHAR(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
 voted_at DATETIME(6) NOT NULL,
 PRIMARY KEY (proposal_id,version_no,voter_provider_id),
 FOREIGN KEY (proposal_id,version_no) REFERENCES l0_proposal_version(proposal_id,version_no)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_outage_evidence (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 node_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 affected_provider_id BIGINT UNSIGNED NULL REFERENCES provider(id),
 observed_at DATETIME(6) NOT NULL,
 evidence_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 source VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 recorded_by VARCHAR(160) CHARACTER SET ascii NOT NULL,
 recorded_at DATETIME(6) NOT NULL,
 active BOOLEAN NOT NULL DEFAULT TRUE,
 cleared_by VARCHAR(160) CHARACTER SET ascii NULL,
 cleared_at DATETIME(6) NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_owner_decision (
 proposal_id BIGINT UNSIGNED PRIMARY KEY REFERENCES l0_proposal(id),
 version_no INT UNSIGNED NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 decision ENUM('approve','reject') CHARACTER SET ascii NOT NULL,
 reason VARCHAR(500) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
 owner_person_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
 owner_login VARCHAR(160) CHARACTER SET ascii NOT NULL,
 decided_at DATETIME(6) NOT NULL,
 FOREIGN KEY (proposal_id,version_no) REFERENCES l0_proposal_version(proposal_id,version_no)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_execution (
 id BIGINT UNSIGNED PRIMARY KEY AUTO_INCREMENT,
 proposal_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES l0_proposal(id),
 request_key VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
 version_no INT UNSIGNED NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 executor_login VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 started_at DATETIME(6) NOT NULL,
 finished_at DATETIME(6) NULL,
 outcome ENUM('succeeded','failed') CHARACTER SET ascii NULL,
 evidence_ref VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NULL,
 FOREIGN KEY (proposal_id,version_no) REFERENCES l0_proposal_version(proposal_id,version_no)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_verification (
 proposal_id BIGINT UNSIGNED PRIMARY KEY REFERENCES l0_proposal(id),
 execution_id BIGINT UNSIGNED NOT NULL UNIQUE REFERENCES l0_execution(id),
 verifier_login VARCHAR(160) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 evidence_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 result ENUM('ok','failed') CHARACTER SET ascii NOT NULL,
 verified_at DATETIME(6) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS l0_decision_event (
 proposal_id BIGINT UNSIGNED NOT NULL REFERENCES l0_proposal(id),
 seq BIGINT UNSIGNED NOT NULL,
 action VARCHAR(24) CHARACTER SET ascii NOT NULL,
 old_state VARCHAR(16) CHARACTER SET ascii NULL, new_state VARCHAR(16) CHARACTER SET ascii NOT NULL,
 version_no INT UNSIGNED NOT NULL,
 fingerprint CHAR(64) CHARACTER SET ascii NOT NULL,
 detail_sha256 CHAR(64) CHARACTER SET ascii NULL,
 actor_ref VARCHAR(160) CHARACTER SET ascii NOT NULL,
 occurred_at DATETIME(6) NOT NULL,
 previous_hash CHAR(64) CHARACTER SET ascii NULL, event_hash CHAR(64) CHARACTER SET ascii NOT NULL,
 PRIMARY KEY (proposal_id,seq)
) ENGINE=InnoDB;

-- The registered roster: the latest committed owner choice and its linked manager identities.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_roster AS
SELECT m.provider_id,p.provider_key,IF(a.id IS NULL,NULL,ident.agent_id) AS agent_id,
 CAST(COALESCE(NULLIF(a.model_family,'other'),pf.model_family,'other') AS CHAR(16) CHARACTER SET ascii) AS model_family
FROM owner_setup_commits c JOIN owner_setup_members m ON m.start_revision=c.start_revision
JOIN provider p ON p.id=m.provider_id AND p.is_active=1
LEFT JOIN owner_manager_identity ident ON ident.provider_id=m.provider_id
LEFT JOIN agent a ON a.id=ident.agent_id AND a.is_active=1 AND a.status='active'
LEFT JOIN l0_provider_family pf ON pf.provider_key=p.provider_key
WHERE c.revision=(SELECT MAX(revision) FROM owner_setup_commits);

DELIMITER //
CREATE OR REPLACE FUNCTION l0_now() RETURNS DATETIME(6) NOT DETERMINISTIC NO SQL SQL SECURITY INVOKER
-- SYSDATE ignores a caller-chosen session timestamp.
RETURN TIMESTAMPADD(MICROSECOND,CAST(UNIX_TIMESTAMP(SYSDATE(6))*1000000 AS SIGNED),'1970-01-01 00:00:00')//

CREATE OR REPLACE FUNCTION l0_event_digest(pid BIGINT UNSIGNED,n BIGINT UNSIGNED,act VARCHAR(24),
 prev_state VARCHAR(16),next_state VARCHAR(16),ver INT UNSIGNED,fp CHAR(64),detail CHAR(64),
 actor VARCHAR(160),stamp DATETIME(6),prior CHAR(64))
RETURNS CHAR(64) CHARACTER SET ascii DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN SHA2(JSON_ARRAY(pid,n,act,prev_state,next_state,ver,fp,detail,actor,
 DATE_FORMAT(stamp,'%Y-%m-%dT%H:%i:%s.%f'),prior),256)//

-- Canonical content: JSON_NORMALIZE output (sorted keys, no whitespace) with only \" \\ \n \t escapes,
-- no numbers and no other control characters. l0_decisions.canonical_content() produces the same bytes.
CREATE OR REPLACE FUNCTION l0_content_valid(doc MEDIUMTEXT CHARACTER SET utf8mb4)
RETURNS BOOLEAN DETERMINISTIC NO SQL SQL SECURITY INVOKER
RETURN doc IS NOT NULL AND JSON_VALID(doc)=1 AND JSON_TYPE(doc)='OBJECT' AND JSON_LENGTH(doc)=4
 AND JSON_CONTAINS_PATH(doc,'all','$.body','$.kind','$.production','$.summary')=1
 AND JSON_TYPE(JSON_EXTRACT(doc,'$.body'))='OBJECT' AND JSON_TYPE(JSON_EXTRACT(doc,'$.kind'))='STRING'
 AND JSON_TYPE(JSON_EXTRACT(doc,'$.production'))='BOOLEAN' AND JSON_TYPE(JSON_EXTRACT(doc,'$.summary'))='STRING'
 AND BINARY JSON_NORMALIZE(doc)=BINARY doc
 AND REGEXP_REPLACE(doc,'\\\\\\\\','') NOT REGEXP '\\\\[^"nt]'
 AND doc NOT REGEXP '[\\x00-\\x1f]'//

CREATE OR REPLACE PROCEDURE l0_append_event(IN pid BIGINT UNSIGNED,IN n BIGINT UNSIGNED,IN act VARCHAR(24),
 IN previous_state VARCHAR(16),IN next_state VARCHAR(16),IN ver INT UNSIGNED,IN fp CHAR(64),IN detail CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE prior CHAR(64) DEFAULT NULL;
 DECLARE stamp DATETIME(6);
 DECLARE actor VARCHAR(160);
 SET stamp=l0_now(), actor=USER();
 IF n>1 THEN
   -- A locking read sees a chain head committed after this transaction's snapshot.
   SELECT event_hash INTO prior FROM l0_decision_event WHERE proposal_id=pid AND seq=n-1 FOR UPDATE;
   IF prior IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='event_chain_incomplete'; END IF;
 END IF;
 INSERT INTO l0_decision_event VALUES(pid,n,act,previous_state,next_state,ver,fp,detail,actor,stamp,prior,
   l0_event_digest(pid,n,act,previous_state,next_state,ver,fp,detail,actor,stamp,prior));
END//
CREATE OR REPLACE TRIGGER l0_proposal_created AFTER INSERT ON l0_proposal FOR EACH ROW
 CALL l0_append_event(NEW.id,NEW.row_version,NEW.last_action,NULL,NEW.state,NEW.current_version,NEW.current_fingerprint,NEW.last_detail)//
CREATE OR REPLACE TRIGGER l0_proposal_changed AFTER UPDATE ON l0_proposal FOR EACH ROW
BEGIN
 IF NEW.row_version<>OLD.row_version+1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='row_version_required'; END IF;
 CALL l0_append_event(NEW.id,NEW.row_version,NEW.last_action,OLD.state,NEW.state,NEW.current_version,NEW.current_fingerprint,NEW.last_detail);
END//
-- Records are append-only, even for an administrator using plain SQL.
CREATE OR REPLACE TRIGGER l0_version_immutable BEFORE UPDATE ON l0_proposal_version FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_version_kept BEFORE DELETE ON l0_proposal_version FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_vote_immutable BEFORE UPDATE ON l0_vote FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_vote_kept BEFORE DELETE ON l0_vote FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_owner_decision_immutable BEFORE UPDATE ON l0_owner_decision FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_verification_immutable BEFORE UPDATE ON l0_verification FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_event_immutable BEFORE UPDATE ON l0_decision_event FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//
CREATE OR REPLACE TRIGGER l0_event_kept BEFORE DELETE ON l0_decision_event FOR EACH ROW
 SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='immutable_record'//

-- Resolve the calling manager from its own local login. Never from a parameter.
CREATE OR REPLACE PROCEDURE l0_caller(OUT aid BIGINT UNSIGNED,OUT pid BIGINT UNSIGNED,OUT fam VARCHAR(16))
SQL SECURITY DEFINER
BEGIN
 SET aid=NULL, pid=NULL, fam=NULL;
 SELECT r.agent_id,r.provider_id,r.model_family INTO aid,pid,fam
 FROM l0_decision_voter v JOIN l0_roster r ON r.agent_id=v.agent_id
 WHERE BINARY v.login_name=BINARY SUBSTRING_INDEX(USER(),'@',1) AND SUBSTRING_INDEX(USER(),'@',-1)='localhost'
 LIMIT 1;
 IF aid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_a_manager'; END IF;
END//

-- Internal: apply the H.5 rules to the locked proposal row. The caller holds the transaction.
CREATE OR REPLACE PROCEDURE l0_evaluate(IN pid BIGINT UNSIGNED)
SQL SECURITY DEFINER
eval_body: BEGIN
 DECLARE k VARCHAR(24);
 DECLARE st VARCHAR(16);
 DECLARE prod BOOLEAN;
 DECLARE n,ver INT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE author BIGINT UNSIGNED;
 DECLARE due DATETIME(6);
 DECLARE approvals,rejects,voted,outages,clear_approvals INT DEFAULT 0;
 DECLARE cross_family BOOLEAN DEFAULT FALSE;
 DECLARE outcome VARCHAR(16) DEFAULT NULL;
 DECLARE why VARCHAR(24) DEFAULT NULL;
 SELECT kind,state,production,electorate_size,current_version,author_family,author_provider_id,deadline_at
   INTO k,st,prod,n,ver,fam,author,due FROM l0_proposal WHERE id=pid FOR UPDATE;
 IF st<>'open' THEN LEAVE eval_body; END IF;
 SELECT COALESCE(SUM(choice='approve'),0),COALESCE(SUM(choice='reject'),0),COUNT(*) INTO approvals,rejects,voted
   FROM l0_vote WHERE proposal_id=pid AND version_no=ver LOCK IN SHARE MODE;
 -- Separate production rule: an approval by another known family; the author's own vote never counts.
 SELECT COUNT(*)>0 INTO cross_family FROM l0_vote WHERE proposal_id=pid AND version_no=ver AND choice='approve'
   AND voter_provider_id<>author AND voter_family<>'other' AND fam<>'other' AND BINARY voter_family<>BINARY fam
   LOCK IN SHARE MODE;
 IF k IN ('data_loss_restore','owner_personal') THEN
   SET outcome='escalated', why='owner_only';
 ELSEIF rejects>0 THEN
   SET outcome='escalated', why='disagreement';
 ELSEIF n=1 THEN
   SET outcome='escalated', why='single_manager';
 ELSEIF k='routine' AND approvals>=2 THEN
   SET outcome='approved';
 ELSEIF k='serious' AND approvals=n THEN
   SET outcome='approved';
 ELSEIF k='outage_fix' AND n<>3 THEN
   SET outcome='escalated', why='outage_rule';
 ELSEIF k='outage_fix' AND approvals=3 THEN
   SET outcome='approved';
 ELSEIF k='outage_fix' AND approvals=2 THEN
   SELECT COUNT(DISTINCT node_key) INTO outages FROM l0_outage_evidence WHERE active LOCK IN SHARE MODE;
   SELECT COUNT(*) INTO clear_approvals FROM l0_vote v WHERE v.proposal_id=pid AND v.version_no=ver AND v.choice='approve'
     AND NOT EXISTS(SELECT 1 FROM l0_outage_evidence e WHERE e.active AND e.affected_provider_id=v.voter_provider_id)
     LOCK IN SHARE MODE;
   IF outages=1 AND clear_approvals=2 THEN SET outcome='approved';
   ELSE SET outcome='escalated', why='outage_unproven';
   END IF;
 ELSEIF voted>=n THEN
   SET outcome='escalated', why='no_quorum';
 END IF;
 IF outcome='approved' AND prod AND NOT cross_family THEN
   -- Two approvals from the author's family wait for another family, or the owner after the deadline.
   SET outcome=IF(voted>=n OR k='outage_fix','escalated',NULL), why='production_family';
 END IF;
 IF outcome IS NULL AND due<=l0_now() THEN SET outcome='escalated', why='deadline'; END IF;
 IF outcome='approved' THEN
   UPDATE l0_proposal SET state='approved',approved_version=ver,escalation_reason=NULL,row_version=row_version+1,
     last_action='approved',last_detail=NULL WHERE id=pid;
 ELSEIF outcome='escalated' THEN
   UPDATE l0_proposal SET state='escalated',escalation_reason=why,row_version=row_version+1,
     last_action='escalated',last_detail=SHA2(why,256) WHERE id=pid;
 END IF;
END//

CREATE OR REPLACE PROCEDURE l0_check_text(IN content MEDIUMTEXT CHARACTER SET utf8mb4,IN deadline_seconds INT)
SQL SECURITY DEFINER
BEGIN
 DECLARE s TEXT CHARACTER SET utf8mb4;
 IF NOT COALESCE(l0_content_valid(content),FALSE) OR JSON_VALUE(content,'$.kind') NOT IN
    ('routine','serious','outage_fix','data_loss_restore','owner_personal') OR LENGTH(content)>1000000 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_content';
 END IF;
 SET s=JSON_VALUE(content,'$.summary');
 -- A summary is shown widely. It must not carry contact details or long identifiers.
 IF CHAR_LENGTH(s) NOT BETWEEN 3 AND 500 OR s REGEXP '[^[:space:]]@[^[:space:]]' OR s REGEXP '[0-9][0-9 ]{7,}[0-9]'
    OR s REGEXP '[\\n\\t]' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='summary_not_allowed';
 END IF;
 IF deadline_seconds IS NULL OR deadline_seconds NOT BETWEEN 60 AND 2592000 THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_deadline';
 END IF;
END//

CREATE OR REPLACE PROCEDURE l0_propose(IN request_key VARCHAR(64),IN content MEDIUMTEXT CHARACTER SET utf8mb4,
 IN deadline_seconds INT)
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,saved BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE fp,existing_fp CHAR(64);
 DECLARE n INT;
 DECLARE stamp DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF request_key IS NULL OR BINARY request_key NOT REGEXP '^[A-Za-z0-9._:-]{8,64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL l0_caller(aid,prov,fam);
 SET fp=SHA2(content,256);
 -- A replay returns the original proposal; a different payload under the same key is a conflict.
 SELECT p.id,v.fingerprint INTO saved,existing_fp FROM l0_proposal p JOIN l0_proposal_version v
   ON v.proposal_id=p.id AND v.version_no=1 WHERE p.idempotency_key=request_key FOR UPDATE;
 IF saved IS NOT NULL THEN
   IF BINARY existing_fp<>BINARY fp OR NOT EXISTS(SELECT 1 FROM l0_proposal WHERE id=saved AND author_agent_id=aid) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
   END IF;
   COMMIT;
   SELECT saved AS proposal_id,1 AS version_no,fp AS fingerprint;
 ELSE
   CALL l0_check_text(content,deadline_seconds);
   SELECT COUNT(*) INTO n FROM l0_roster;
   IF n NOT BETWEEN 1 AND 3 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='roster_unavailable'; END IF;
   SET stamp=l0_now();
   INSERT INTO l0_proposal(idempotency_key,kind,production,summary,author_login,author_agent_id,author_provider_id,
     author_family,deadline_at,state,electorate_size,current_version,current_fingerprint,last_action,last_detail,created_at)
   VALUES(request_key,JSON_VALUE(content,'$.kind'),JSON_EXTRACT(content,'$.production')='true',
     JSON_VALUE(content,'$.summary'),USER(),aid,prov,fam,stamp+INTERVAL deadline_seconds SECOND,'open',n,1,fp,
     'proposed',fp,stamp);
   SET saved=LAST_INSERT_ID();
   INSERT INTO l0_proposal_version VALUES(saved,1,content,fp,USER(),stamp);
   INSERT INTO l0_proposal_elector SELECT saved,provider_id,agent_id,model_family FROM l0_roster;
   CALL l0_evaluate(saved);
   COMMIT;
   SELECT saved AS proposal_id,1 AS version_no,fp AS fingerprint;
 END IF;
END//

-- Only the author revises. A new version invalidates every earlier vote.
CREATE OR REPLACE PROCEDURE l0_revise(IN pid BIGINT UNSIGNED,IN expected_row BIGINT UNSIGNED,
 IN content MEDIUMTEXT CHARACTER SET utf8mb4,IN deadline_seconds INT)
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,author,row_now BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE st,k VARCHAR(24);
 DECLARE prod BOOLEAN;
 DECLARE ver INT UNSIGNED;
 DECLARE fp CHAR(64);
 DECLARE stamp DATETIME(6);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 CALL l0_caller(aid,prov,fam);
 SELECT state,kind,production,author_agent_id,row_version,current_version INTO st,k,prod,author,row_now,ver
   FROM l0_proposal WHERE id=pid FOR UPDATE;
 IF st IS NULL OR author<>aid THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_author'; END IF;
 IF expected_row IS NULL OR expected_row<>row_now THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stale_row_version'; END IF;
 IF st NOT IN ('open','escalated') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='proposal_closed'; END IF;
 CALL l0_check_text(content,deadline_seconds);
 IF BINARY JSON_VALUE(content,'$.kind')<>BINARY k OR (JSON_EXTRACT(content,'$.production')='true')<>prod THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='kind_immutable';
 END IF;
 SET fp=SHA2(content,256), stamp=l0_now();
 INSERT INTO l0_proposal_version VALUES(pid,ver+1,content,fp,USER(),stamp);
 UPDATE l0_proposal SET current_version=ver+1,current_fingerprint=fp,summary=JSON_VALUE(content,'$.summary'),
   state='open',escalation_reason=NULL,deadline_at=stamp+INTERVAL deadline_seconds SECOND,
   row_version=row_version+1,last_action='revised',last_detail=fp WHERE id=pid;
 CALL l0_evaluate(pid);
 COMMIT;
 SELECT pid AS proposal_id,ver+1 AS version_no,fp AS fingerprint;
END//

CREATE OR REPLACE PROCEDURE l0_vote(IN pid BIGINT UNSIGNED,IN ver INT UNSIGNED,IN fp CHAR(64),
 IN choice_key VARCHAR(8),IN why VARCHAR(500) CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE st,k VARCHAR(24);
 DECLARE cur_ver INT UNSIGNED;
 DECLARE cur_fp CHAR(64);
 DECLARE due DATETIME(6);
 DECLARE prior_choice VARCHAR(8);
 DECLARE prior_fp CHAR(64);
 DECLARE prior_reason VARCHAR(500) CHARACTER SET utf8mb4;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF choice_key IS NULL OR BINARY choice_key NOT IN ('approve','reject','abstain') OR why IS NULL
    OR CHAR_LENGTH(why) NOT BETWEEN 1 AND 500 OR fp IS NULL OR BINARY fp NOT REGEXP '^[0-9a-f]{64}$' OR ver IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL l0_caller(aid,prov,fam);
 SELECT state,kind,current_version,current_fingerprint,deadline_at INTO st,k,cur_ver,cur_fp,due
   FROM l0_proposal WHERE id=pid FOR UPDATE;
 IF st IS NULL OR NOT EXISTS(SELECT 1 FROM l0_proposal_elector WHERE proposal_id=pid AND provider_id=prov AND agent_id=aid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_an_elector';
 END IF;
 IF k='owner_personal' THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='owner_only'; END IF;
 SELECT choice,fingerprint,reason INTO prior_choice,prior_fp,prior_reason FROM l0_vote
   WHERE proposal_id=pid AND version_no=ver AND voter_provider_id=prov LOCK IN SHARE MODE;
 IF prior_choice IS NOT NULL THEN
   -- An identical retry is idempotent. A changed vote on the same version is refused.
   IF BINARY prior_choice<>BINARY choice_key OR BINARY prior_fp<>BINARY fp OR BINARY prior_reason<>BINARY why THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='vote_conflict';
   END IF;
   COMMIT;
   SELECT pid AS proposal_id,(SELECT state FROM l0_proposal WHERE id=pid) AS state;
 ELSE
   IF ver<>cur_ver THEN
     IF EXISTS(SELECT 1 FROM l0_proposal_version WHERE proposal_id=pid AND version_no=ver AND BINARY fingerprint=BINARY fp) THEN
       SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stale_version';
     END IF;
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fingerprint_mismatch';
   END IF;
   IF BINARY fp<>BINARY cur_fp THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fingerprint_mismatch'; END IF;
   IF st='open' AND due<=l0_now() THEN
     CALL l0_evaluate(pid);
     COMMIT;
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='deadline_passed';
   END IF;
   -- Votes on a restore with data loss stay advisory while the owner decides.
   IF NOT (st='open' OR (st='escalated' AND k='data_loss_restore')) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='voting_closed';
   END IF;
   INSERT INTO l0_vote VALUES(pid,ver,fp,prov,aid,USER(),fam,choice_key,why,l0_now());
   UPDATE l0_proposal SET row_version=row_version+1,last_action=CONCAT('vote_',choice_key),
     last_detail=SHA2(JSON_ARRAY(prov,ver,fp,choice_key,why),256) WHERE id=pid;
   CALL l0_evaluate(pid);
   COMMIT;
   SELECT pid AS proposal_id,(SELECT state FROM l0_proposal WHERE id=pid) AS state;
 END IF;
END//

CREATE OR REPLACE PROCEDURE l0_cancel(IN pid BIGINT UNSIGNED,IN expected_row BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,author,row_now BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE st VARCHAR(16);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 CALL l0_caller(aid,prov,fam);
 SELECT state,author_agent_id,row_version INTO st,author,row_now FROM l0_proposal WHERE id=pid FOR UPDATE;
 IF st IS NULL OR author<>aid THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_author'; END IF;
 IF expected_row IS NULL OR expected_row<>row_now THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stale_row_version'; END IF;
 IF st NOT IN ('open','escalated') THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='proposal_closed'; END IF;
 UPDATE l0_proposal SET state='cancelled',row_version=row_version+1,last_action='cancelled',last_detail=NULL WHERE id=pid;
 COMMIT;
END//

-- Escalate every open proposal whose deadline has passed. Safe to call repeatedly.
CREATE OR REPLACE PROCEDURE l0_refresh()
SQL SECURITY DEFINER
BEGIN
 DECLARE done BOOLEAN DEFAULT FALSE;
 DECLARE pid BIGINT UNSIGNED;
 DECLARE expired CURSOR FOR SELECT id FROM l0_proposal WHERE state='open' AND deadline_at<=l0_now() ORDER BY id;
 DECLARE CONTINUE HANDLER FOR NOT FOUND SET done=TRUE;
 OPEN expired;
 each_one: LOOP
   FETCH expired INTO pid;
   IF done THEN LEAVE each_one; END IF;
   BEGIN
     DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
     START TRANSACTION;
     IF EXISTS(SELECT 1 FROM l0_proposal WHERE id=pid AND state='open' FOR UPDATE) THEN CALL l0_evaluate(pid); END IF;
     COMMIT;
   END;
 END LOOP;
 CLOSE expired;
 SELECT COUNT(*) AS awaiting_owner FROM l0_proposal WHERE state='escalated';
END//

CREATE OR REPLACE PROCEDURE l0_outage_record(IN node VARCHAR(64),IN affected VARCHAR(40),IN observed DATETIME(6),
 IN evidence CHAR(64),IN origin VARCHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,affected_id BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 CALL l0_caller(aid,prov,fam);
 IF node IS NULL OR BINARY node NOT REGEXP '^[A-Za-z0-9._:-]{1,64}$' OR observed IS NULL OR observed>l0_now()
    OR evidence IS NULL OR BINARY evidence NOT REGEXP '^[0-9a-f]{64}$'
    OR origin IS NULL OR BINARY origin NOT REGEXP '^[A-Za-z0-9._:-]{1,64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 IF affected IS NOT NULL THEN
   SELECT provider_id INTO affected_id FROM l0_roster WHERE BINARY provider_key=BINARY affected;
   IF affected_id IS NULL OR affected_id=prov THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 END IF;
 IF EXISTS(SELECT 1 FROM l0_outage_evidence WHERE active AND BINARY node_key=BINARY node FOR UPDATE) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='outage_already_recorded';
 END IF;
 INSERT INTO l0_outage_evidence(node_key,affected_provider_id,observed_at,evidence_sha256,source,recorded_by,recorded_at)
   VALUES(node,affected_id,observed,evidence,origin,USER(),l0_now());
 COMMIT;
 SELECT LAST_INSERT_ID() AS outage_id;
END//

CREATE OR REPLACE PROCEDURE l0_outage_clear(IN outage_id BIGINT UNSIGNED)
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 CALL l0_caller(aid,prov,fam);
 UPDATE l0_outage_evidence SET active=FALSE,cleared_by=USER(),cleared_at=l0_now() WHERE id=outage_id AND active;
 IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='outage_not_active'; END IF;
 COMMIT;
END//

-- The owner decides only through the owner console identity, never a manager login.
CREATE OR REPLACE PROCEDURE owner_l0_decide(IN pid BIGINT UNSIGNED,IN ver INT UNSIGNED,IN fp CHAR(64),
 IN decision_key VARCHAR(8),IN why VARCHAR(500) CHARACTER SET utf8mb4)
SQL SECURITY DEFINER
BEGIN
 DECLARE who BIGINT UNSIGNED;
 DECLARE st VARCHAR(16);
 DECLARE cur_ver INT UNSIGNED;
 DECLARE cur_fp CHAR(64);
 DECLARE prior_decision VARCHAR(8);
 DECLARE prior_fp CHAR(64);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF decision_key IS NULL OR BINARY decision_key NOT IN ('approve','reject') OR why IS NULL OR CHAR_LENGTH(why) NOT BETWEEN 1 AND 500
    OR fp IS NULL OR BINARY fp NOT REGEXP '^[0-9a-f]{64}$' OR ver IS NULL THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 SELECT id INTO who FROM person WHERE person_key='foundation-owner' AND kind='owner' AND is_active=1 LOCK IN SHARE MODE;
 IF who IS NULL OR SUBSTRING_INDEX(USER(),'@',-1)<>'localhost' OR EXISTS(SELECT 1 FROM l0_decision_voter
    WHERE BINARY login_name=BINARY SUBSTRING_INDEX(USER(),'@',1)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='owner_identity_required';
 END IF;
 SELECT state,current_version,current_fingerprint INTO st,cur_ver,cur_fp FROM l0_proposal WHERE id=pid FOR UPDATE;
 IF st IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='proposal_unavailable'; END IF;
 SELECT decision,fingerprint INTO prior_decision,prior_fp FROM l0_owner_decision WHERE proposal_id=pid LOCK IN SHARE MODE;
 IF prior_decision IS NOT NULL THEN
   IF BINARY prior_decision<>BINARY decision_key OR BINARY prior_fp<>BINARY fp THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='already_decided';
   END IF;
 ELSE
   IF ver<>cur_ver THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='stale_version'; END IF;
   IF BINARY fp<>BINARY cur_fp THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fingerprint_mismatch'; END IF;
   IF st='open' THEN
     CALL l0_evaluate(pid);
     SELECT state INTO st FROM l0_proposal WHERE id=pid;
   END IF;
   -- The owner may stop an open proposal, but approves only what the rules handed over.
   IF NOT (st='escalated' OR (st='open' AND decision_key='reject')) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='owner_decision_not_required';
   END IF;
   INSERT INTO l0_owner_decision VALUES(pid,ver,fp,decision_key,why,who,USER(),l0_now());
   UPDATE l0_proposal SET state=IF(decision_key='approve','owner_decided','rejected'),
     approved_version=IF(decision_key='approve',ver,NULL),row_version=row_version+1,
     last_action=CONCAT('owner_',decision_key),last_detail=SHA2(JSON_ARRAY(who,ver,fp,decision_key,why),256) WHERE id=pid;
 END IF;
 COMMIT;
 SELECT pid AS proposal_id,(SELECT state FROM l0_proposal WHERE id=pid) AS state;
END//

-- Start the single execution of the finally approved version. A replay with the same key is idempotent.
CREATE OR REPLACE PROCEDURE l0_execute_begin(IN pid BIGINT UNSIGNED,IN ver INT UNSIGNED,IN fp CHAR(64),IN request_key VARCHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,exec_id BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE st VARCHAR(16);
 DECLARE ok_ver INT UNSIGNED;
 DECLARE ok_fp CHAR(64);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF request_key IS NULL OR BINARY request_key NOT REGEXP '^[A-Za-z0-9._:-]{8,64}$' OR ver IS NULL
    OR fp IS NULL OR BINARY fp NOT REGEXP '^[0-9a-f]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL l0_caller(aid,prov,fam);
 SELECT p.state,p.approved_version,v.fingerprint INTO st,ok_ver,ok_fp FROM l0_proposal p
   LEFT JOIN l0_proposal_version v ON v.proposal_id=p.id AND v.version_no=p.approved_version WHERE p.id=pid FOR UPDATE;
 SELECT id INTO exec_id FROM l0_execution WHERE proposal_id=pid LOCK IN SHARE MODE;
 IF exec_id IS NOT NULL THEN
   IF NOT EXISTS(SELECT 1 FROM l0_execution WHERE id=exec_id AND BINARY l0_execution.request_key=BINARY request_key
      AND version_no=ver AND BINARY fingerprint=BINARY fp AND BINARY executor_login=BINARY USER()) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='already_executing';
   END IF;
 ELSE
   IF st IS NULL OR st NOT IN ('approved','owner_decided') OR ok_ver IS NULL THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_approved';
   END IF;
   IF ver<>ok_ver THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='version_not_approved'; END IF;
   IF BINARY fp<>BINARY ok_fp THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='fingerprint_mismatch'; END IF;
   INSERT INTO l0_execution(proposal_id,request_key,version_no,fingerprint,executor_login,started_at)
     VALUES(pid,request_key,ver,fp,USER(),l0_now());
   SET exec_id=LAST_INSERT_ID();
   UPDATE l0_proposal SET state='executing',row_version=row_version+1,last_action='execution_started',
     last_detail=SHA2(request_key,256) WHERE id=pid;
 END IF;
 COMMIT;
 SELECT exec_id AS execution_id;
END//

CREATE OR REPLACE PROCEDURE l0_execute_finish(IN pid BIGINT UNSIGNED,IN request_key VARCHAR(64),
 IN outcome_key VARCHAR(10),IN evidence VARCHAR(255))
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,exec_id BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE prior_outcome VARCHAR(10);
 DECLARE prior_evidence VARCHAR(255);
 DECLARE locked BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF outcome_key IS NULL OR BINARY outcome_key NOT IN ('succeeded','failed') OR evidence IS NULL
    OR BINARY evidence NOT REGEXP '^[A-Za-z0-9._:/#-]{1,255}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL l0_caller(aid,prov,fam);
 SELECT id INTO locked FROM l0_proposal WHERE id=pid FOR UPDATE;
 SELECT id,outcome,evidence_ref INTO exec_id,prior_outcome,prior_evidence FROM l0_execution
   WHERE proposal_id=pid AND BINARY l0_execution.request_key=BINARY request_key AND BINARY executor_login=BINARY USER()
   FOR UPDATE;
 IF exec_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='execution_unavailable'; END IF;
 IF prior_outcome IS NOT NULL THEN
   IF BINARY prior_outcome<>BINARY outcome_key OR BINARY prior_evidence<>BINARY evidence THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='execution_finished';
   END IF;
 ELSE
   UPDATE l0_execution SET outcome=outcome_key,evidence_ref=evidence,finished_at=l0_now() WHERE id=exec_id;
   UPDATE l0_proposal SET state=IF(outcome_key='succeeded','executed','failed'),row_version=row_version+1,
     last_action=CONCAT('execution_',outcome_key),last_detail=SHA2(evidence,256) WHERE id=pid;
 END IF;
 COMMIT;
 SELECT exec_id AS execution_id;
END//

-- Verification is a separate record by a different login than the executor.
CREATE OR REPLACE PROCEDURE l0_verify(IN pid BIGINT UNSIGNED,IN result_key VARCHAR(8),IN evidence CHAR(64))
SQL SECURITY DEFINER
BEGIN
 DECLARE aid,prov,exec_id BIGINT UNSIGNED;
 DECLARE fam VARCHAR(16);
 DECLARE st VARCHAR(16);
 DECLARE executor VARCHAR(160);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 IF result_key IS NULL OR BINARY result_key NOT IN ('ok','failed') OR evidence IS NULL OR BINARY evidence NOT REGEXP '^[0-9a-f]{64}$' THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request';
 END IF;
 CALL l0_caller(aid,prov,fam);
 SELECT p.state,e.id,e.executor_login INTO st,exec_id,executor FROM l0_proposal p
   LEFT JOIN l0_execution e ON e.proposal_id=p.id WHERE p.id=pid FOR UPDATE;
 IF st IS NULL OR st<>'executed' OR exec_id IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='not_executed'; END IF;
 IF BINARY executor=BINARY USER() THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='verifier_must_differ'; END IF;
 INSERT INTO l0_verification VALUES(pid,exec_id,USER(),evidence,result_key,l0_now());
 UPDATE l0_proposal SET state=IF(result_key='ok','verified','failed'),row_version=row_version+1,
   last_action=CONCAT('verified_',result_key),last_detail=evidence WHERE id=pid;
 COMMIT;
END//
DELIMITER ;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_proposal_tally AS
SELECT p.id AS proposal_id,
 COALESCE(SUM(v.choice='approve'),0) AS approvals,COALESCE(SUM(v.choice='reject'),0) AS rejections,
 COALESCE(SUM(v.choice='abstain'),0) AS abstentions
FROM l0_proposal p LEFT JOIN l0_vote v ON v.proposal_id=p.id AND v.version_no=p.current_version GROUP BY p.id;

-- A bound manager sees every proposal and the exact current content it votes on.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW l0_manager_proposals AS
SELECT p.id AS proposal_id,p.idempotency_key,p.kind,p.production,p.summary,p.state,p.escalation_reason,
 p.electorate_size,p.current_version,p.current_fingerprint,p.approved_version,p.row_version,p.deadline_at,
 ap.provider_key AS author_provider,p.author_family,t.approvals,t.rejections,t.abstentions,v.content
FROM l0_proposal p JOIN provider ap ON ap.id=p.author_provider_id JOIN l0_proposal_tally t ON t.proposal_id=p.id
JOIN l0_proposal_version v ON v.proposal_id=p.id AND v.version_no=p.current_version
WHERE EXISTS(SELECT 1 FROM l0_decision_voter b JOIN l0_roster r ON r.agent_id=b.agent_id
 WHERE BINARY b.login_name=BINARY SUBSTRING_INDEX(USER(),'@',1) AND SUBSTRING_INDEX(USER(),'@',-1)='localhost');

-- Owner console: everything, with open proposals past their deadline shown as awaiting the owner.
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_l0_decisions AS
SELECT p.id AS proposal_id,p.kind,p.production,p.summary,p.state,
 IF(p.state='open' AND p.deadline_at<=UTC_TIMESTAMP(6),'deadline',p.escalation_reason) AS escalation_reason,
 (p.state='escalated' OR (p.state='open' AND p.deadline_at<=UTC_TIMESTAMP(6))) AS awaiting_owner,
 p.electorate_size,p.current_version,p.current_fingerprint,p.approved_version,p.row_version,p.deadline_at,
 ap.provider_key AS author_provider,p.author_family,t.approvals,t.rejections,t.abstentions,v.content
FROM l0_proposal p JOIN provider ap ON ap.id=p.author_provider_id JOIN l0_proposal_tally t ON t.proposal_id=p.id
JOIN l0_proposal_version v ON v.proposal_id=p.id AND v.version_no=p.current_version
WHERE EXISTS (SELECT 1 FROM person WHERE person_key='foundation-owner' AND is_active=1);

CREATE ROLE IF NOT EXISTS nexus_l0_manager;
GRANT SELECT ON nexus.l0_manager_proposals TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_propose TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_revise TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_vote TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_cancel TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_refresh TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_outage_record TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_outage_clear TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_execute_begin TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_execute_finish TO nexus_l0_manager;
GRANT EXECUTE ON PROCEDURE nexus.l0_verify TO nexus_l0_manager;
GRANT SELECT ON nexus.owner_console_l0_decisions TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_l0_decide TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.l0_refresh TO nexus_owner_console;
-- The installer binds no manager login. An administrator grants nexus_l0_manager and adds l0_decision_voter.
