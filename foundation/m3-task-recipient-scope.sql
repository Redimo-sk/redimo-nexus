-- SPDX-License-Identifier: AGPL-3.0-only
-- A thread-only shadow lease does not establish a provider or recipient identity.
-- Provider-directed messages remain owner-visible records for the authorized route.
USE nexus;
DELIMITER //
CREATE OR REPLACE TRIGGER m3_shadow_recipient_scope BEFORE UPDATE ON m3_task FOR EACH ROW
BEGIN
 IF OLD.message_id IS NOT NULL AND NEW.state IN ('leased','effect_started','reported')
 AND EXISTS (SELECT 1 FROM owner_message m WHERE m.id=OLD.message_id AND
   (m.draft_provider_id IS NOT NULL OR EXISTS
    (SELECT 1 FROM owner_message_recipient r WHERE r.message_id=m.id))) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='scope_unavailable';
 END IF;
END//
DELIMITER ;
