-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
DELIMITER //
CREATE OR REPLACE PROCEDURE readiness_grok_window(IN cid CHAR(36), IN observed DATETIME(3),
 IN used DECIMAL(5,1), IN reset_time DATETIME(3))
SQL SECURITY DEFINER
BEGIN
 CALL readiness_personal_check('grok','subscription','grok_device',cid);
 IF used IS NULL OR used NOT BETWEEN 0 AND 100 OR reset_time IS NULL OR reset_time<=observed
 OR reset_time>observed+INTERVAL 32 DAY THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_grok_window';
 END IF;
 CALL readiness_put_window(cid,observed,'credits',used,NULL,reset_time,'device_app',0,NULL);
END//
DELIMITER ;
GRANT EXECUTE ON PROCEDURE nexus.readiness_grok_window TO nexus_owner_console;
