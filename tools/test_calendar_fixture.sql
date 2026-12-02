-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see foundation/ADDITIONAL-TERMS.md.
USE nexus;
SET @owner=(SELECT id FROM person WHERE person_key='foundation-owner');
SET @provider=(SELECT id FROM provider WHERE provider_key='codex');
INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,
 price_amount,currency,period_end,payment_status,status_checked_at,evidence_level,source,owner_person_id,created_by)
 VALUES('fixture-plan',@provider,'Fixture plan','synthetic','subscription','synthetic',4.00,'EUR',
        UTC_DATE()+INTERVAL 3 DAY,'paid','2025-01-02','bank','fixture',@owner,'test');
SET @sub=LAST_INSERT_ID();
INSERT INTO payment_event(subscription_id,event_kind,occurred_at,amount,currency,evidence_source,verified_at,source,created_by)
 VALUES(@sub,'charge','2025-01-02',4,'EUR','bank_statement','2025-01-02','fixture','test');
INSERT INTO seat(seat_key,subscription_id,provider_id,product,status,source,owner_person_id,created_by)
 VALUES('fixture-seat',@sub,@provider,'fixture','active','fixture',@owner,'test');
SET @seat=LAST_INSERT_ID();
INSERT INTO seat_limit_window(seat_id,window_kind,used_pct,measured_at,measure_method,source)
 VALUES(@seat,'weekly',37.0,'2025-01-03','fixture','device_app');
INSERT INTO agent(agent_key,display_name,agent_kind,model_family,status,seat_id,source,owner_person_id,created_by)
 VALUES('fixture-agent','Fixture worker','worker','other','active',@seat,'fixture',@owner,'test');
INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,payer_label,source,created_by)
 VALUES('foreign-plan',@provider,'Outside owner scope','','subscription','','fixture','test');
