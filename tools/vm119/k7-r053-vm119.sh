#!/bin/bash
# R-053 na VM 119: vyradenie skúšobných botov K7 iris a eunomia podľa ID a premenovanie identity iris na k7-skuska-iris,
# aby vlastník mohol v karte založiť nového bota "iris" (architekt 11. 12. 2026, qms 7134/7136, variant a).
# Grok Boti 11. 12. 2026. Spúšťa LEN Nasadzovanie po áno architekta, po R6a3e, po snímke VM 119.
#   sudo bash k7-r053-vm119.sh suchy   -> všetko v transakcii, na konci ROLLBACK (predvolené)
#   sudo bash k7-r053-vm119.sh ostro   -> to isté, na konci COMMIT
# Nič sa nemaže (žiadny DELETE). Rozsah k7-skuska (projekt, vlákno, k7_bot_scope) OSTÁVA aktívny: je to úroveň
# rozhovoru botov, z ktorej karta zakladá botov a v ktorej žijú boti B1 (preto NIE k7-vyradenie-po-skuske.sql).
# Pevné kontroly: obe ID, ich mená a zdroj bot-gateway-k7; presne 2 vyradené boty a 1 premenovaný riadok;
# inak SIGNAL, klient skončí s chybou a transakcia sa zahodí.
# Audit: UPDATE bot zapíšu spúšťače auditu; k7_bot_identity spúšťač auditu nemá, preto skript vypíše stav pred a po
# (id, meno, bot) a Nasadzovanie výpis priloží k záznamu zmeny.
# Skúšku v dielni robí tools/test-b1-grok-nexus.sh (premenovaná K7 identita iris -> nový iris cez kartu), s ID z
# jednorazovej DB dosadenými (sed) namiesto pevných ID z VM 119; inak je text skriptu ten istý.
set -euo pipefail
export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin
REZIM=${1:-suchy}
IRIS_ID=idt_c2a923cd1c874fb1
EUNOMIA_ID=idt_96e75108a1214cba
SOCK=${K7_R053_SOCKET:-/run/mysqld/mysqld.sock}   # sudo prostredie zahodí; len pre jednorazovú DB v dielni
MARIADB=${K7_R053_MARIADB:-mariadb}
case $REZIM in suchy) KONIEC=ROLLBACK;; ostro) KONIEC=COMMIT;; *) echo "režim: suchy | ostro" >&2; exit 2;; esac
[[ $IRIS_ID =~ ^idt_[0-9a-f]{16}$ && $EUNOMIA_ID =~ ^idt_[0-9a-f]{16}$ ]] || { echo "zlé ID" >&2; exit 2; }
echo "R-053 VM 119, režim $REZIM, $(date -u +%Y-%m-%dT%H:%M:%SZ), iris=$IRIS_ID eunomia=$EUNOMIA_ID"
"$MARIADB" --no-defaults --socket="$SOCK" -u root --table nexus <<SQL
SET @iris='$IRIS_ID', @eunomia='$EUNOMIA_ID';
SET @nexus_request_id='r053-vm119-$REZIM';
START TRANSACTION;
SELECT 'pred' AS stav,i.id,i.agent_key,i.connection_id,b.id AS bot_id,b.bot_key,b.status,b.is_active,b.source
FROM k7_bot_identity i JOIN bot b ON b.id=i.bot_id WHERE i.id IN (@iris,@eunomia) ORDER BY i.id;
DELIMITER //
BEGIN NOT ATOMIC
  IF (SELECT COUNT(*) FROM k7_bot_identity i JOIN bot b ON b.id=i.bot_id
      WHERE ((i.id=@iris AND BINARY i.agent_key='iris' AND b.bot_key='iris')
          OR (i.id=@eunomia AND BINARY i.agent_key='eunomia' AND b.bot_key='eunomia'))
        AND b.source='bot-gateway-k7')<>2 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='r053_identity_nesedia';
  END IF;
  IF EXISTS (SELECT 1 FROM k7_bot_identity WHERE BINARY agent_key='k7-skuska-iris') THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='r053_nove_meno_obsadene';
  END IF;
END//
DELIMITER ;
UPDATE bot b JOIN k7_bot_identity i ON i.bot_id=b.id
   SET b.is_active=0,b.status='retired',b.valid_to=CURRENT_TIMESTAMP(3)
 WHERE i.id IN (@iris,@eunomia) AND b.source='bot-gateway-k7' AND b.is_active=1;
SET @vyradene=ROW_COUNT();
UPDATE k7_bot_identity i JOIN bot b ON b.id=i.bot_id
   SET i.agent_key='k7-skuska-iris'
 WHERE i.id=@iris AND BINARY i.agent_key='iris' AND b.is_active=0 AND b.status='retired';
SET @premenovane=ROW_COUNT();
DELIMITER //
BEGIN NOT ATOMIC
  IF @vyradene<>2 OR @premenovane<>1 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='r053_pocet_riadkov_nesedi';
  END IF;
  IF EXISTS (SELECT 1 FROM k7_bot_identity WHERE BINARY agent_key IN ('iris','grok-bot')) THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='r053_meno_stale_obsadene';
  END IF;
  IF (SELECT COUNT(*) FROM k7_bot_active_scope)<>1 THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='r053_rozsah_nie_je_aktivny';
  END IF;
END//
DELIMITER ;
SELECT @vyradene AS vyradene_boty,@premenovane AS premenovane_identity,
       (SELECT COUNT(*) FROM k7_bot_active_scope) AS aktivny_rozsah,
       (SELECT COUNT(*) FROM k7_bot_members WHERE agent_id IN (@iris,@eunomia)) AS v_pohlade_k7_bot_members;
SELECT 'po' AS stav,i.id,i.agent_key,i.connection_id,b.id AS bot_id,b.bot_key,b.status,b.is_active,b.valid_to
FROM k7_bot_identity i JOIN bot b ON b.id=i.bot_id WHERE i.id IN (@iris,@eunomia) ORDER BY i.id;
$KONIEC;
SELECT '$KONIEC' AS koniec;
SQL
echo "VYSLEDOK PASS ($REZIM, $KONIEC)"
