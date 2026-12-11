-- NAHRADENÉ 11. 12. 2026 (architekt qms 7139): NESPÚŠŤAŤ. Zatvorenie projektu k7-skuska by zrušilo jedinú úroveň
-- rozhovoru botov (k7_bot_active_scope): karta by nezaložila bota (neznama_uroven) a boti B1 by zmizli.
-- Náhrada: tools/vm119/k7-r053-vm119.sh (vyradí len skúšobné boty iris a eunomia podľa ID, premenuje iris, úroveň ostáva).
-- Ochrana: kým existuje aktívna úroveň botov, súbor skončí chybou ešte pred transakciou (klient mariadb sa zastaví).
USE nexus;
DELIMITER //
BEGIN NOT ATOMIC
  IF EXISTS (SELECT 1 FROM k7_bot_active_scope) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='nahradene_k7_r053_uroven_botov_je_aktivna';
  END IF;
END//
DELIMITER ;
-- K7: vyradenie skúšobných botov na VM 119 po skončení výnimky R-053 (No-Delete, architekt 8. 12. 2026).
-- Spúšťa Nasadzovanie AŽ PO `sudo nexus-bot odvolaj --uroven K7-skuska iris` a to isté pre `eunomia`.
-- Nič sa nemaže: projekt k7-skuska, QA vlákno, správy, potvrdenky, odvolania a audit ostávajú ako doklad skúšky.
-- Fyzické odstránenie len na rozhodnutie CEO.
--   * bot: is_active=0, status='retired', valid_to=teraz. Pohľad k7_bot_members identitu vylúči, procedúry K7
--     vrátia `zla_identita`, konzola ju neponúkne a odoslanie na ňu vráti `recipient_unavailable`.
--   * project: is_active=0, status='closed', valid_to=teraz. Pohľad owner_console_threads vlákno vylúči,
--     k7_bot_active_scope je prázdny, procedúry K7 vrátia `neznama_uroven`, konzola K7 vlákno neukáže.
-- Suchý beh: celý súbor s ROLLBACK namiesto COMMIT. Oba behy skončia rc 0 a vypíšu 2 a 1. Opakovaný beh vypíše 0 a 0.
USE nexus;
START TRANSACTION;
UPDATE bot SET is_active=0, status='retired', valid_to=CURRENT_TIMESTAMP(3)
 WHERE source='bot-gateway-k7' AND bot_key IN ('iris','eunomia') AND is_active=1;
SELECT ROW_COUNT() AS vyradene_boty;
UPDATE project SET is_active=0, status='closed', valid_to=CURRENT_TIMESTAMP(3)
 WHERE project_key='k7-skuska' AND source='bot-gateway-k7' AND is_active=1;
SELECT ROW_COUNT() AS vyradeny_rozsah;
COMMIT;
