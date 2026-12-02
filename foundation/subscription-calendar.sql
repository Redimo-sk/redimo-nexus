-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
USE nexus;
CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_calendar_subscriptions AS
SELECT s.id,s.plan_name,v.provider_key,v.display_name AS provider,s.price_amount,s.currency,s.cadence,
 s.renews_at,s.period_end,s.payment_status,s.status_checked_at,s.evidence_level,s.source,
 SHA2(JSON_ARRAY(s.plan_name,s.price_amount,s.currency,s.renews_at,s.period_end,s.cadence,
       (SELECT MAX(e.id) FROM payment_event e WHERE e.subscription_id=s.id AND e.source='owner-calendar')),256) AS revision,
 (SELECT MAX(e.id) FROM payment_event e WHERE e.subscription_id=s.id AND e.source='owner-calendar') AS manual_event
FROM subscription s JOIN provider v ON v.id=s.provider_id
JOIN person o ON o.id=s.owner_person_id AND o.person_key='foundation-owner' AND o.is_active=1
WHERE s.is_active=1 AND s.valid_from<=CURRENT_TIMESTAMP(3) AND (s.valid_to IS NULL OR s.valid_to>CURRENT_TIMESTAMP(3));

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_calendar_charges AS
SELECT e.subscription_id,e.occurred_at,e.amount,e.currency,e.evidence_source,e.verified_at
FROM owner_calendar_subscriptions s JOIN payment_event e ON e.id=(
 SELECT q.id FROM payment_event q WHERE q.subscription_id=s.id AND q.event_kind='charge'
 ORDER BY q.occurred_at DESC,q.id DESC LIMIT 1);

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_calendar_agents AS
SELECT DISTINCT r.agent_key,r.display_name,s.id AS subscription_id
FROM owner_readiness_scope r JOIN owner_console_threads t ON t.id=r.thread_id AND t.thread_key='first'
JOIN seat x ON x.id=r.seat_id
JOIN owner_calendar_subscriptions s ON s.id=x.subscription_id AND s.provider_key=r.provider_key
WHERE x.is_active=1 AND x.valid_from<=CURRENT_TIMESTAMP(3) AND (x.valid_to IS NULL OR x.valid_to>CURRENT_TIMESTAMP(3));

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_calendar_providers AS
SELECT p.provider_key,p.display_name FROM provider p
JOIN person o ON o.person_key='foundation-owner' AND o.is_active=1
WHERE p.is_active=1 AND (p.owner_person_id IS NULL OR p.owner_person_id=o.id)
AND p.valid_from<=CURRENT_TIMESTAMP(3) AND (p.valid_to IS NULL OR p.valid_to>CURRENT_TIMESTAMP(3));

DROP PROCEDURE IF EXISTS owner_save_schedule;
DELIMITER //
CREATE PROCEDURE owner_save_schedule(IN rid CHAR(36),IN sid BIGINT UNSIGNED,IN prior CHAR(64),IN provider_in VARCHAR(80),
 IN plan_in VARCHAR(120),IN amount_in DECIMAL(14,2),IN currency_in CHAR(3),IN due_in DATE,IN cadence_in VARCHAR(10))
SQL SECURITY DEFINER
proc: BEGIN
 DECLARE oid,vid,target,seen BIGINT UNSIGNED;
 DECLARE actual,payload,old_hash CHAR(64);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 IF rid IS NULL OR rid NOT REGEXP BINARY '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  OR plan_in IS NULL OR CHAR_LENGTH(TRIM(plan_in))=0 OR amount_in IS NULL OR amount_in<0
  OR due_in IS NULL OR currency_in IS NULL OR currency_in NOT REGEXP BINARY '^[A-Z]{3}$'
  OR cadence_in IS NULL OR cadence_in NOT IN ('monthly','annual','irregular')
  OR (sid IS NULL)<>(prior IS NULL) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 START TRANSACTION;
 SELECT id INTO oid FROM person WHERE person_key='foundation-owner' AND is_active=1 FOR UPDATE;
 SELECT p.id INTO vid FROM provider p JOIN owner_calendar_providers v ON v.provider_key=p.provider_key
 WHERE BINARY p.provider_key=BINARY provider_in LOCK IN SHARE MODE;
 IF oid IS NULL OR vid IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='invalid_request'; END IF;
 IF sid IS NOT NULL THEN
  -- Acquire the canonical row before the transaction's first consistent read.
  SELECT id INTO target FROM subscription WHERE id=sid AND owner_person_id=oid AND provider_id=vid FOR UPDATE;
  IF target IS NULL THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
 END IF;
 SET payload=SHA2(JSON_ARRAY(sid,prior,provider_in,plan_in,amount_in,currency_in,due_in,cadence_in),256);
 SELECT e.subscription_id,e.evidence_ref INTO seen,old_hash FROM payment_event e
 JOIN owner_calendar_subscriptions s ON s.id=e.subscription_id WHERE e.source='owner-calendar' AND e.source_ref=rid;
 IF seen IS NOT NULL THEN
  IF NOT (BINARY old_hash <=> BINARY payload) THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
  COMMIT; SELECT seen AS id; LEAVE proc;
 END IF;
 IF sid IS NULL THEN
  IF EXISTS(SELECT 1 FROM owner_calendar_subscriptions WHERE provider_key=provider_in AND plan_name=plan_in) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict';
  END IF;
  INSERT INTO subscription(subscription_key,provider_id,plan_name,account_label,billing_kind,price_amount,currency,
   cadence,renews_at,payer_label,source,owner_person_id,created_by)
  VALUES(CONCAT('calendar-',rid),vid,plan_in,'','subscription',amount_in,currency_in,cadence_in,due_in,'','owner-calendar',oid,'owner-console');
  SET target=LAST_INSERT_ID();
 ELSE
  SELECT revision INTO actual FROM owner_calendar_subscriptions WHERE id=target;
  IF actual IS NULL OR BINARY actual<>BINARY prior THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='request_conflict'; END IF;
  UPDATE subscription SET plan_name=plan_in,price_amount=amount_in,currency=currency_in,cadence=cadence_in,renews_at=due_in
   WHERE id=target;
 END IF;
 INSERT INTO payment_event(subscription_id,event_kind,occurred_at,amount,currency,evidence_source,evidence_ref,source,source_ref,created_by)
 VALUES(target,'plan_change',UTC_TIMESTAMP(3),amount_in,currency_in,'manual',payload,'owner-calendar',rid,'owner-console');
 COMMIT; SELECT target AS id;
END//
DELIMITER ;
GRANT SELECT ON nexus.owner_calendar_subscriptions TO nexus_owner_console;
GRANT SELECT ON nexus.owner_calendar_providers TO nexus_owner_console;
GRANT SELECT ON nexus.owner_calendar_agents TO nexus_owner_console;
GRANT SELECT ON nexus.owner_calendar_charges TO nexus_owner_console;
GRANT EXECUTE ON PROCEDURE nexus.owner_save_schedule TO nexus_owner_console;
