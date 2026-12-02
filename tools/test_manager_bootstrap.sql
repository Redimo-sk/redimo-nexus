-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Disposable fixture. Insert private canaries before exercising the real HTTP and worker paths.
USE nexus;
CALL owner_post_files((SELECT id FROM owner_thread WHERE thread_key='first'),UUID(),'SYNTHETIC_PRIVATE_MESSAGE',
    JSON_ARRAY(JSON_OBJECT('name','SYNTHETIC_PRIVATE_FILENAME.txt','data',TO_BASE64('SYNTHETIC_PRIVATE_BYTES'))));
INSERT INTO device(device_key,display_name,device_class,device_kind,source,created_by)
VALUES ('synthetic-test-device','SYNTHETIC_PRIVATE_HOST','K1','server','test','test');
