-- SPDX-License-Identifier: AGPL-3.0-only
-- Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Nexus schema test: valid rows (made-up sample data only). Run after the migration and the reference data.
USE nexus;
INSERT INTO person (person_key,display_name,kind,source,created_by) VALUES ('owner','Owner','owner','test','test');
INSERT INTO provider (provider_key,display_name,source,created_by) VALUES ('example-ai','Example AI','test','test');
INSERT INTO subscription (subscription_key,provider_id,plan_name,account_label,billing_kind,price_amount,currency,payer_label,source,created_by) VALUES ('sub-1',1,'Pro','acct-1','subscription',20.00,'EUR','Owner','test','test');
INSERT INTO payment_event (subscription_id,event_kind,occurred_at,amount,currency,evidence_source,source,source_ref,created_by) VALUES (1,'charge','2026-11-01 00:00:00',20.00,'EUR','invoice','test','pay-1','test');
INSERT INTO device (device_key,display_name,device_class,device_kind,agent_use,user_consent,source,created_by) VALUES ('laptop-a','Laptop A','K3','notebook','seat','not_needed','test','test');
INSERT INTO device (device_key,display_name,device_class,device_kind,agent_use,user_consent,source,created_by) VALUES ('laptop-guest','Guest laptop','K4','notebook','none','pending','test','test');
INSERT INTO device_interface (device_id,mac,interface_kind,source) VALUES (1,'aa:bb:cc:dd:ee:01','wifi','test'),(1,'aa:bb:cc:dd:ee:02','ethernet','test');
INSERT INTO device_capacity (device_id,measured_at,ram_total_mb,ram_free_mb,battery_pct,source) VALUES (1,'2026-11-29 11:13:00',11881,10604,100.0,'ssh_probe');
INSERT INTO provider_rule (provider_id,product,usage_mode,decision,source_url,source_checked_at,source,created_by) VALUES (1,'example-cli','woken_session','allowed','https://example.com/terms','2026-11-29 10:00:00','test','test');
INSERT INTO provider_rule (provider_id,product,usage_mode,source,created_by) VALUES (1,'example-app','manual_only','test','test');
INSERT INTO seat (seat_key,subscription_id,provider_id,product,allowed_rule_id,autonomy_level,trust_level_code,primary_device_id,source,created_by) VALUES ('seat-1',1,1,'example-cli',1,2,'D2',1,'test','test');
INSERT INTO seat (seat_key,subscription_id,provider_id,product,source,created_by) VALUES ('seat-manual',1,1,'example-app','test','test');
INSERT INTO seat_limit_window (seat_id,window_kind,used_pct,resets_at,measured_at,measure_method,source) VALUES
 (1,'weekly',9.0,'2026-12-06 06:00:00','2026-11-29 11:00:00','app_usage','device_app'),(1,'weekly',20.0,'2026-12-06 06:00:00','2026-11-29 12:08:00','app_usage','device_app'),
 (1,'five_hour',35.0,'2026-11-29 15:00:00','2026-11-29 12:08:00','app_usage','device_app');
INSERT INTO agent (agent_key,display_name,agent_kind,model_family,seat_id,primary_device_id,autonomy_level,trust_level_code,source,created_by) VALUES ('agent-1','Agent One','deputy','anthropic',1,1,2,'D2','test','test');
INSERT INTO app_client (device_id,product,os_user,signed_in_seat_id,agent_id,auth_state,source,created_by) VALUES (1,'example-cli','user',1,1,'signed_in','test','test');
INSERT INTO bot (bot_key,display_name,provider_id,bot_kind,controlled_by,source,created_by) VALUES ('bot-1','Bot One',1,'grok_bot','core','test','test');
INSERT INTO identity (identity_key,agent_id,gateway,trust_level_code,auth_method,secret_ref,state,source,created_by) VALUES ('id-agent-1',1,'lan','D2','vault_helper','nexus.agent-1.key','active','test','test');
INSERT INTO identity (identity_key,bot_id,gateway,trust_level_code,auth_method,state,source,created_by) VALUES ('id-bot-1',1,'none','D4','none','disabled','test','test');
INSERT INTO org_unit (unit_key,display_name,unit_kind,source,created_by) VALUES ('exec','Executive','executive','test','test');
INSERT INTO org_unit (unit_key,display_name,parent_id,unit_kind,source,created_by) VALUES ('dev','Development',1,'department','test','test');
INSERT INTO `role` (role_key,display_name,org_unit_id,role_kind,scope_json,source,created_by) VALUES ('ceo','CEO',1,'ceo','{"all":true}','test','test');
INSERT INTO `role` (role_key,display_name,org_unit_id,parent_role_id,role_kind,source,created_by) VALUES ('deputy-1','Deputy 1',1,1,'deputy_agent','test','test');
INSERT INTO role_assignment (role_id,person_id,source,created_by) VALUES (1,1,'test','test');
INSERT INTO role_assignment (role_id,agent_id,source,created_by) VALUES (2,1,'test','test');
INSERT INTO project (project_key,display_name,org_unit_id,lead_role_id,source,created_by) VALUES ('proj-1','Project One',2,2,'test','test');
INSERT INTO project_member (project_id,agent_id,member_role,source,created_by) VALUES (1,1,'lead','test','test');
INSERT INTO import_run (started_at,source_snapshot_at,importer_commit,run_mode,created_by) VALUES (NOW(3),NOW(3),REPEAT('a',40),'dry_run','test');
INSERT INTO import_record (import_run_id,source_table,source_pk,row_hash,row_json) VALUES (1,'legacy_agents','1',REPEAT('b',64),'{"agent_key":"x"}');
INSERT INTO import_conflict (import_run_id,conflict_type,severity,entity_type,source_a,source_a_pk,fingerprint) VALUES (1,'host_mismatch','low','agent','legacy_agents','1',REPEAT('c',64));
INSERT INTO import_conflict (import_run_id,conflict_type,severity,entity_type,source_a,source_a_pk,value_hidden,fingerprint) VALUES (1,'secret_in_data','high','identity','legacy_keys','k1',1,REPEAT('d',64));
SELECT 'ROW_COUNT', (SELECT COUNT(*) FROM person)+(SELECT COUNT(*) FROM provider)+(SELECT COUNT(*) FROM subscription)+(SELECT COUNT(*) FROM payment_event)+(SELECT COUNT(*) FROM device)+(SELECT COUNT(*) FROM device_interface)
 +(SELECT COUNT(*) FROM device_capacity)+(SELECT COUNT(*) FROM provider_rule)+(SELECT COUNT(*) FROM seat)+(SELECT COUNT(*) FROM seat_limit_window)+(SELECT COUNT(*) FROM agent)+(SELECT COUNT(*) FROM app_client)+(SELECT COUNT(*) FROM bot)
 +(SELECT COUNT(*) FROM identity)+(SELECT COUNT(*) FROM org_unit)+(SELECT COUNT(*) FROM `role`)+(SELECT COUNT(*) FROM role_assignment)+(SELECT COUNT(*) FROM project)+(SELECT COUNT(*) FROM project_member)+(SELECT COUNT(*) FROM import_run)
 +(SELECT COUNT(*) FROM import_record)+(SELECT COUNT(*) FROM import_conflict)+(SELECT COUNT(*) FROM trust_level) AS total;
SELECT 'TREE_EDGES', COUNT(*) FROM v_org_tree_edge;
SELECT 'LATEST_WEEKLY_LIMIT', used_pct FROM v_seat_limit_latest WHERE seat_id = 1 AND window_kind = 'weekly';
SELECT 'DEFAULT_SEAT', autonomy_level, trust_level_code, status, pii_allowed FROM seat WHERE seat_key = 'seat-manual';
