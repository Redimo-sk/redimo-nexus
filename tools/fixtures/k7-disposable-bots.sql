-- SPDX-License-Identifier: AGPL-3.0-only
-- Synthetic data for the disposable K7 database test only. Never run on an owner database.
INSERT IGNORE INTO bot(bot_key,display_name,provider_id,bot_kind,controlled_by,status,owner_person_id,source,created_by)
SELECT names.agent_key,names.display_name,p.id,'grok_bot','owner_only','active',o.id,'bot-gateway-k7','migration-0076'
FROM provider p JOIN person o ON o.person_key='foundation-owner'
CROSS JOIN (SELECT 'iris' AS agent_key,'Iris' AS display_name UNION ALL SELECT 'eunomia','Eunomia') names
WHERE p.provider_key='grokbot';
INSERT IGNORE INTO k7_bot_role VALUES ('skusobny-bot',
    JSON_ARRAY('spravy.citat','spravy.pisat','spravy.potvrdit','pripojenie.connect','pripojenie.renew'));
INSERT IGNORE INTO k7_bot_identity(id,bot_id,agent_key,role_key)
SELECT CONCAT('idt_',LOWER(HEX(RANDOM_BYTES(8)))),
       b.id,b.bot_key,'skusobny-bot'
FROM bot b JOIN provider p ON p.id=b.provider_id
WHERE b.source='bot-gateway-k7' AND b.bot_key IN ('iris','eunomia') AND p.provider_key='grokbot';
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
