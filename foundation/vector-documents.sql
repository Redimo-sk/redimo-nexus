-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS vector_document_grant (
    upload_id BIGINT UNSIGNED NOT NULL,
    person_id BIGINT UNSIGNED NOT NULL REFERENCES person(id),
    approved_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
    indexed_sha CHAR(64) CHARACTER SET ascii COLLATE ascii_bin,
    cleanup_pending BOOLEAN NOT NULL DEFAULT FALSE,
    modified_at DATETIME(6) NOT NULL DEFAULT UTC_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    PRIMARY KEY(upload_id,person_id),
    FOREIGN KEY(upload_id) REFERENCES owner_message_upload(id) ON DELETE CASCADE
) ENGINE=InnoDB;
CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW owner_vector_projects AS
SELECT t.id AS thread,p.id AS project,o.id AS person_id
FROM owner_thread t JOIN project p ON p.id=t.project_id
JOIN person o ON o.id=t.owner_id AND o.id=p.owner_person_id
WHERE o.person_key='foundation-owner' AND o.is_active AND p.is_active AND p.status='active'
 AND CURRENT_TIMESTAMP(3)>=o.valid_from AND (o.valid_to IS NULL OR CURRENT_TIMESTAMP(3)<o.valid_to)
 AND CURRENT_TIMESTAMP(3)>=p.valid_from AND (p.valid_to IS NULL OR CURRENT_TIMESTAMP(3)<p.valid_to);
CREATE OR REPLACE ALGORITHM=MERGE SQL SECURITY DEFINER VIEW owner_vector_documents AS
SELECT p.thread,p.project,p.person_id,u.id AS doc,u.name,SHA2(u.content,256) AS current_sha,g.approved_sha,g.indexed_sha,g.cleanup_pending
FROM owner_vector_projects p JOIN owner_message m ON m.thread_id=p.thread
JOIN owner_message_upload u ON u.message_id=m.id
LEFT JOIN vector_document_grant g ON g.upload_id=u.id AND g.person_id=p.person_id
WHERE LOWER(u.name) REGEXP '[.](txt|md)$' AND OCTET_LENGTH(u.content) BETWEEN 1 AND 8192;
DELIMITER //
CREATE OR REPLACE PROCEDURE owner_vector_permission(IN tid INT UNSIGNED,IN docid BIGINT UNSIGNED,IN action_name VARCHAR(10),IN digest CHAR(64))
SQL SECURITY DEFINER
BEGIN
    DECLARE who BIGINT UNSIGNED DEFAULT NULL;
    DECLARE actual CHAR(64);
    SELECT d.person_id,SHA2(u.content,256) INTO who,actual FROM owner_vector_documents d
        JOIN owner_message_upload u ON u.id=d.doc WHERE d.thread=tid AND d.doc=docid FOR UPDATE;
    IF who IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='vector_denied'; END IF;
    IF action_name='grant' THEN
        INSERT INTO vector_document_grant(upload_id,person_id,approved_sha) VALUES(docid,who,actual)
        ON DUPLICATE KEY UPDATE indexed_sha=IF(approved_sha <=> VALUES(approved_sha),indexed_sha,NULL),
            approved_sha=VALUES(approved_sha),cleanup_pending=FALSE;
    ELSEIF action_name='revoke' THEN
        UPDATE vector_document_grant SET approved_sha=NULL,cleanup_pending=TRUE WHERE upload_id=docid AND person_id=who;
    ELSEIF action_name='indexed' AND BINARY digest=BINARY actual THEN
        IF NOT EXISTS(SELECT 1 FROM vector_document_grant WHERE upload_id=docid
                AND person_id=who AND BINARY approved_sha=BINARY actual) THEN
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='vector_denied';
        END IF;
        UPDATE vector_document_grant SET indexed_sha=digest WHERE upload_id=docid AND person_id=who;
    ELSEIF action_name='cleaned' THEN
        DELETE FROM vector_document_grant WHERE upload_id=docid AND person_id=who AND approved_sha IS NULL;
    ELSE SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='vector_denied';
    END IF;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_vector_projects TO nexus_owner_console;
GRANT SELECT ON nexus.owner_vector_documents TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_vector_permission TO nexus_owner_console;
