-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS owner_thread_primary_change (
 thread_id INT UNSIGNED NOT NULL REFERENCES owner_thread(id),
 revision BIGINT UNSIGNED NOT NULL,
 request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
 provider_key VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin,
 connection_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin,
 CHECK ((provider_key IS NULL) = (connection_id IS NULL)),
 PRIMARY KEY(thread_id,revision), UNIQUE KEY request_per_thread(thread_id,request_id)
) ENGINE=InnoDB;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_thread_primary_choice AS
 SELECT DISTINCT s.thread_id,s.provider_key,s.connection_id
 FROM owner_readiness_scope s JOIN owner_console_threads t ON t.id=s.thread_id AND t.thread_key='first'
 JOIN owner_console_thread_members m ON m.thread_id=s.thread_id AND m.provider_key=s.provider_key
 WHERE s.local_manager=1 AND s.identity_ok=1 AND s.authenticated=1 AND s.availability IN ('ready','busy')
 AND s.measured_at BETWEEN TIMESTAMPADD(SECOND,-s.fresh_seconds,UTC_TIMESTAMP(3)) AND UTC_TIMESTAMP(3)
 AND s.received_at BETWEEN TIMESTAMPADD(SECOND,-s.fresh_seconds,UTC_TIMESTAMP(3)) AND UTC_TIMESTAMP(3)
 AND (s.provider_key<>'codex' OR (s.access_mode='subscription' AND BINARY s.access_method='chatgpt_device'))
 AND (s.provider_key<>'claude' OR EXISTS (
   SELECT 1 FROM owner_first_terminal_address a WHERE a.thread_id=s.thread_id AND a.connection_id=s.connection_id
 ));

DELIMITER //
CREATE OR REPLACE PROCEDURE owner_thread_primary_read(IN tid INT UNSIGNED)
SQL SECURITY DEFINER READS SQL DATA
BEGIN
 IF NOT EXISTS(SELECT 1 FROM owner_console_threads WHERE id=tid AND thread_key='first') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='primary_owner_required';
 END IF;
 SELECT revision,provider_key,connection_id FROM owner_thread_primary_change WHERE thread_id=tid ORDER BY revision DESC LIMIT 1;
 SELECT provider_key,connection_id FROM owner_thread_primary_choice WHERE thread_id=tid ORDER BY provider_key,connection_id;
END//
CREATE OR REPLACE PROCEDURE owner_thread_primary_choose(IN tid INT UNSIGNED,IN base BIGINT UNSIGNED,
 IN rid CHAR(36),IN wanted VARCHAR(40),IN cid CHAR(36),IN confirmed BOOLEAN)
SQL SECURITY DEFINER MODIFIES SQL DATA
choose_it: BEGIN
 DECLARE locked INT UNSIGNED DEFAULT NULL;
 DECLARE current_rev,prior BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SELECT t.id INTO locked FROM owner_thread t JOIN owner_console_threads v ON v.id=t.id
 WHERE t.id=tid AND t.thread_key='first' FOR UPDATE;
 IF locked IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='primary_owner_required'; END IF;
 IF NOT (confirmed <=> 1) OR base IS NULL OR rid IS NULL OR rid NOT REGEXP '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
 OR ((wanted IS NULL)<>(cid IS NULL)) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 SELECT MAX(revision) INTO prior FROM owner_thread_primary_change WHERE thread_id=tid AND request_id=BINARY rid;
 IF prior IS NOT NULL THEN
   IF NOT EXISTS(SELECT 1 FROM owner_thread_primary_change WHERE thread_id=tid AND revision=prior
       AND prior=base+1 AND provider_key <=> BINARY wanted AND connection_id <=> BINARY cid) THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
   END IF;
   COMMIT; LEAVE choose_it;
 END IF;
 SELECT COALESCE(MAX(revision),0) INTO current_rev FROM owner_thread_primary_change WHERE thread_id=tid;
 IF current_rev<>base THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 IF wanted IS NOT NULL AND NOT EXISTS(SELECT 1 FROM owner_thread_primary_choice
    WHERE thread_id=tid AND provider_key=BINARY wanted AND connection_id=BINARY cid) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable';
 END IF;
 INSERT INTO owner_thread_primary_change VALUES(tid,base+1,rid,wanted,cid);
 COMMIT;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_thread_primary_read TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_thread_primary_choose TO nexus_owner_console;

-- The receipt stores the generation used for a local address, without message text.
CREATE TABLE IF NOT EXISTS owner_message_primary_receipt (
 message_id BIGINT UNSIGNED PRIMARY KEY REFERENCES owner_message(id),
 thread_id INT UNSIGNED NOT NULL, revision BIGINT UNSIGNED NOT NULL,
 FOREIGN KEY(thread_id,revision) REFERENCES owner_thread_primary_change(thread_id,revision)
) ENGINE=InnoDB;
DELIMITER //
CREATE OR REPLACE TRIGGER owner_message_bind_primary AFTER INSERT ON owner_message FOR EACH ROW
BEGIN
 DECLARE selected_revision BIGINT UNSIGNED;
 DECLARE live_connection CHAR(36);
 IF @nx_primary_rid IS NOT NULL AND BINARY NEW.request_id=BINARY @nx_primary_rid THEN
   SELECT revision INTO selected_revision FROM owner_thread_primary_change WHERE thread_id=NEW.thread_id
   ORDER BY revision DESC LIMIT 1 LOCK IN SHARE MODE;
   IF selected_revision IS NULL OR selected_revision<>@nx_primary_revision THEN
     SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable';
   END IF;
   SELECT c.connection_id INTO live_connection FROM owner_thread_primary_choice c
   JOIN readiness_selected current_generation ON current_generation.connection_id=c.connection_id
   JOIN readiness_report evidence ON evidence.connection_id=current_generation.connection_id AND evidence.authenticated=1
   JOIN owner_thread_primary_change p ON p.thread_id=c.thread_id AND p.provider_key=BINARY c.provider_key AND p.connection_id=c.connection_id
   WHERE p.thread_id=NEW.thread_id AND p.revision=selected_revision AND p.connection_id=BINARY @nx_primary_cid
   AND p.provider_key=BINARY @nx_primary_provider LOCK IN SHARE MODE;
   IF live_connection IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='recipient_unavailable'; END IF;
   INSERT INTO owner_message_primary_receipt VALUES(NEW.id,NEW.thread_id,selected_revision);
 END IF;
END//
CREATE OR REPLACE PROCEDURE owner_post_primary(IN dest INT UNSIGNED,IN rid CHAR(36),IN content TEXT,IN files MEDIUMTEXT,
 IN provider_name VARCHAR(40), IN cid CHAR(36), IN rev BIGINT UNSIGNED, IN online_slots TEXT)
SQL SECURITY DEFINER MODIFIES SQL DATA
BEGIN
 DECLARE mid BIGINT UNSIGNED;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN
   SET @nx_primary_rid=NULL,@nx_primary_revision=NULL,@nx_primary_provider=NULL,@nx_primary_cid=NULL;
   RESIGNAL;
 END;
 IF cid IS NULL OR provider_name IS NULL OR rev IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 SET @nx_primary_rid=rid,@nx_primary_revision=rev,@nx_primary_provider=provider_name,@nx_primary_cid=cid;
 CALL owner_store_message(dest,rid,content,files,NULL,JSON_ARRAY(provider_name),online_slots,mid);
 SET @nx_primary_rid=NULL,@nx_primary_revision=NULL,@nx_primary_provider=NULL,@nx_primary_cid=NULL;
 IF NOT EXISTS(SELECT 1 FROM owner_message_primary_receipt r JOIN owner_thread_primary_change p
    ON p.thread_id=r.thread_id AND p.revision=r.revision WHERE r.message_id=mid AND r.thread_id=dest
    AND r.revision=rev AND p.connection_id=BINARY cid AND p.provider_key=BINARY provider_name) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
 END IF;
 SELECT mid AS message_id;
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.owner_post_primary TO nexus_owner_console;
