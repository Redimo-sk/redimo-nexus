# Grok v Nexuse (B1, typ bota `grok-nexus`)

Bot beží priamo v Nexuse na predplatnom Groka držiteľa. Nepotrebuje verejnú adresu, tunel, konektor na grok.com ani
kopírovanie textov. Vlastník ho založí v karte botov: otvorí kartu, vyberie typ „Grok v Nexuse“ a meno, potvrdí
(pri inej úrovni ešte vyberie úroveň).

## Časti

| Časť | Súbor | Úloha |
|---|---|---|
| Migrácia 0089 | `foundation/b1-grok-nexus.sql` | typ `grok-nexus`, profil bota s verziami, limity, fronta, účet `nexus-grok-nexus` |
| Migrácia 0090 | `foundation/b1-grok-measure.sql` | procedúra `b1_grok_window`: spúšťač zapíše vlastné meranie Groka (len účet `nexus-grok-nexus`) |
| Karta botov | `foundation/bot_connect.py`, `foundation/bot-connect.js` | založenie, odvolanie, obnova, podiel botov, pokyny, veta o limite |
| Brána | `brana-botov/brana_boti.py` (+ kópia `foundation/grokbot-k7-brana_boti.py`) | vnútorné pripojenie s generáciou, socket `b1.sock`, granty |
| Spúšťač | `foundation/grok_nexus_spustac.py`, `foundation/grokbot-grok-nexus.unit` (inštaluje ho install_grokbot.py ako redimo-nexus-grok-nexus.service) | budenie z DB fronty, prijatie limitu, beh bota pod UID držiteľa |
| Proces bota | `foundation/grok_nexus_bot.py` | hub_inbox, hub_reply (kľúč idempotencie), hub_ack |
| Izolácia bota | `foundation/grok_nexus_seccomp.py` | filter seccomp pred spustením bota: žiadny nový soket AF_UNIX (mysqld.sock, MCP a bridge sokety sú nedostupné), bot bez filtra odmietne bežať |
| Hranica modelu | `foundation/grok_nexus_model.py` | jedna odpoveď Groka cez existujúci adaptér, bez nástrojov |

## Totožnosť a grant

- Každý bot má vlastnú identitu v jadre (`owner_create_bot`, rola `bot-zakladny`), vlastné pripojenie `con_…`
  s generáciou v bráne a vlastnú reláciu Groka (UUID odvodené z identity). Riadok v `task_agent_binding` nemá
  (variant A) a nikdy nepoužije login `<holder>-grok` manažéra.
- Grant pripojenia vydáva brána len spúšťaču (`b1.sock`, SO_PEERCRED = účet `nexus-grok-nexus`, socket 0600 + ACL).
  Grant je viazaný na pripojenie a generáciu, v stave brány je len sha256 a nový grant zruší starý.
- Proces bota grant nikdy nedostane. Nástroje volá cez vlastnú rúru spúšťača a spúšťač k volaniu pridá grant
  práve tohto bota. Bot A preto nemôže použiť grant bota B ani pod tým istým UID; brána navyše odmietne grant
  cudzieho pripojenia (`cudzi-grant`) a jadro odmietne cudziu správu.

## Odvolanie, obnova, reštart

`disconnect` odvolá len dané pripojenie (generácia +1, jadro dostane odvolanie). Spoločné prihlásenie Groka v domove
držiteľa (A1) sa nemení. `refresh` vytvorí nové vnútorné pripojenie, hneď spojené. Stav brány aj jadra je trvalý,
reštart služieb ho nemení; spúšťač si po reštarte vezme nové granty.

## Limity

Podiel botov je predvolene 40 % týždenného čerpania (karta: 0–80 %), delený rovnomerne alebo váhou. Od 80 % celkového
čerpania odpovedajú boti len na priame správy vlastníka, od 95 % sú zastavení. Bez čerstvého merania (najviac
15 minút, jediné aktívne miesto Grok) sa bot nespustí a karta to povie. Spotreba sa meria v DB Nexusu
(`seat_limit_window`) pred behom a po ňom. Platené čerpanie sa nikdy nezapína.

Meranie robí spúšťač sám (migrácia 0090): pred prijatím bota, ak je posledné meranie staršie ako minúta, a po každom
behu. Krátky beh toho istého programu pod UID držiteľa prečíta zahrnuté čerpanie predplatného (profil botov pod jeho
zámkom, len požiadavka billing aplikácie Grok, žiadny ťah modelu) a zapíše ho procedúrou `b1_grok_window` (zdroj
`device_app`, metóda `b1:spustac`). Meranie nikdy nebeží súčasne s behom bota. Čas merania vzniká hneď pri čítaní, ešte
pod zámkom profilu; procedúra odmietne meranie staršie ako posledné platné (`stare_meranie`) aj nižšie percento v tom
istom okne (`regres`), a to atomicky (zámok riadku miesta, čítanie v READ COMMITTED). Do denníka ide len výsledok a čas (`grok_measured`), inak len kód: `grok_measure_failed`
(čítanie zlyhalo, nič sa nezapíše, ďalší pokus o minútu) a `grok_measure_unrecorded` (DB meranie nezapísala, ďalší
pokus o minútu). Meranie hneď po behu bota na minútu nečaká. Natívna relácia Groka v konzole naďalej zapisuje svoje
merania; manažér Groka cez spúšťač bridge žiadne nezapisuje.

Každý beh bota sa zapíše pred spustením (`b1_bot_run`) a započíta sa práve raz, len platným meraním urobeným po jeho
skončení (`b1_bot_run_close`). Spúšťač po konci behu najprv urobí nové meranie; bez platného merania po konci beh
ostane otvorený a kým je niektorý beh otvorený, nový bot sa nespustí (otvorené behy prechádza po stránkach, kým nie je
výsledok prázdny). Beh sa ukončí len pri preukázanom konci procesu: spúšťač, ktorý ho zastavil, potvrdí koniec
procesu; neskorší spúšťač (na stroji beží len jeden: flock na priečinku
konfigurácie, platí v každom sieťovom aj súborovom mennom priestore; druhý skončí s `launcher_busy`) ukončí cudzí beh, len keď zapísaný proces
(pid a čas jeho štartu) už neexistuje. Ak proces po zastavení nekončí, beh dostane stav zaseknutý (`stuck_at`),
v denníku je `bot_stuck` a kým sa koniec procesu nepotvrdí, nespustí sa nič ďalšie. Bot sa nespustí, ak sa okno
resetuje skôr ako najdlhší beh s rezervou (`bot_waits` s kódom `pred_resetom`). Spotreba v okne len rastie, takže
rozdiel môže
spotrebu bota len nadhodnotiť, nie podhodnotiť (zámok cez meranie, beh a meranie zámerne nie je, aby manažér Groka
nečakal minúty). V tom istom okne platí: rozdiel po meraní mínus pred meraním je aspoň vlastná spotreba bota a do
kvóty bota sa započíta celý rozdiel, teda aj prípadná spotreba manažéra. `overlap=1` má beh, keď medzi jeho začiatkom
a meraním, ktoré ho započítalo, prišlo meranie natívnej relácie, alebo keď sa časovo prekrýva s iným behom (oba behy; každé označenie je v `b1_bot_run_audit` s časom,
dôvodom a druhým behom a už započítanému behu sa mení len príznak, nie nameraná hodnota);
`overlap=0` nedokazuje, že bot bol sám (manažér cez spúšťač bridge meranie nezapisuje). Ak beh napriek tomu prejde
resetom okna, započíta sa (100 − pred) + po, horná hranica spotreby v starom aj novom okne (nikdy záporná a nikdy
menšia ako vlastná spotreba bota), a beh má `reset_crossed=1`. Riadok behu odkazuje na svoj záznam v `b1_bot_usage`
(`usage_id`). Výpadok DB pri prijatí bota nechá bota čakať (`bot_waits` s kódom
`prijatie_…`), nikdy ho nespustí.

## Samostatnosť

Žiadna väzba na systémy Redima; inštancia funguje sama (pravidlo 132).
