-- SPDX-License-Identifier: AGPL-3.0-only
-- Synthetic data for the disposable B1 database test only. Never run on an owner database.
-- The bot conversation scope (as tools/fixtures/k7-disposable-bots.sql, without its trial bots) and a Grok
-- subscription seat whose usage the test sets through seat_limit_window (device app measurements).
INSERT IGNORE INTO project(project_key,display_name,owner_person_id,status,source,created_by)
SELECT 'k7-skuska','K7 – skúška botov',id,'active','bot-gateway-k7','migration-0076'
FROM person WHERE person_key='foundation-owner';
INSERT IGNORE INTO owner_thread(thread_key,owner_id,project_id,title)
SELECT 'k7-skuska',owner_person_id,id,display_name FROM project
WHERE project_key='k7-skuska' AND source='bot-gateway-k7';
INSERT IGNORE INTO k7_bot_scope
SELECT 1,t.id,CONCAT('lvl_',LOWER(HEX(RANDOM_BYTES(8)))),'K7-skuska' FROM owner_thread t
JOIN project p ON p.id=t.project_id AND p.owner_person_id=t.owner_id
WHERE t.thread_key='k7-skuska' AND p.project_key='k7-skuska' AND p.source='bot-gateway-k7';
INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payment_status,payer_label,
                         source,owner_person_id,created_by)
SELECT 'b1-qa-grok',p.id,'Grok (synthetic)','qa-holder','subscription','paid','qa','b1-qa',o.id,'b1-qa'
FROM provider p JOIN person o ON o.person_key='foundation-owner' WHERE p.provider_key='grok';
INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,source,owner_person_id,created_by)
SELECT 'b1-qa-grok-seat',s.id,s.provider_id,'grok-build','active','b1-qa',s.owner_person_id,'b1-qa'
FROM subscription s WHERE s.subscription_key='b1-qa-grok';
