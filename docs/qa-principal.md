# Samostatný testovací účet v hlavnom portáli

Inštalácia predvolene ponúka existujúce vlastnícke prihlásenie. Voliteľný účet QA používa vlastný lokálny účet Ubuntu a PAM, vlastnú reláciu HTTPS, súhlas, dva rozhovory a samostatnú databázu `nexus_qa` na tom istom serveri MariaDB. Na webe má prístup k histórii, zloženiu testovacej správy a odhláseniu. Terminál a Cockpit ostávajú vyhradené vlastníkovi.

## Príprava správcom

1. Over aktívne vydanie, jeho manifest a bežiacu službu PAM. Priprav samostatný lokálny účet Ubuntu pre QA s UID aspoň 1000 a bez správcovských skupín alebo oprávnení. Použi osobitný účet aj pre autorizovaného prijímateľa. Jeho vlastný konektor a kvóta musia patriť do testovacieho rozsahu. Účet portálu a účet prijímateľa musia byť odlišné. Prihlasovací údaj QA poskytni obvyklým kontrolovaným spôsobom.
2. Cez schváleného správcu aplikuj voliteľný súbor `qa-workspace.sql` z aktívneho vydania na ten istý server MariaDB. Štandardná aktualizácia ho nespúšťa. Služba portálu používa existujúci účet `nexus-console@localhost`. Prideľ mu rolu `nexus_qa_console` príkazom `GRANT nexus_qa_console TO 'nexus-console'@'localhost';`. Bez tohto pridelenia prihlásenie QA vráti chybu 503. Over, že SQL účet prijímateľa existuje výhradne lokálne, používa `unix_socket`, má rovnaké meno ako jeho POSIX účet a nemá prístup k tabuľkám portálu. Prideľ mu iba rolu `nexus_qa_receiver`.
3. Priprav dve nové UUIDv4, jedno pre registráciu QA a jedno pre konkrétneho prijímateľa. V administrátorskej transakcii založ registráciu, počiatočný súhlas, obe vlákna a schválenú väzbu. Príklad nižšie používa pomenované parametre dôveryhodného databázového klienta. Všetky hodnoty musia pochádzať z overeného priradenia.

```sql
USE nexus_qa;
START TRANSACTION;
INSERT INTO enrollment(id,unix_uid,username,enabled) VALUES (:enrollment,:uid,:username,1);
INSERT INTO qa_consent(enrollment_id) VALUES (:enrollment);
INSERT INTO qa_thread(enrollment_id,title) VALUES (:enrollment,'Skúška doručenia'),(:enrollment,'Druhý rozhovor');
INSERT INTO recipient(id,enrollment_id,provider,display_name,db_login,enabled)
VALUES (:recipient,:enrollment,:provider,:display_name,:receiver_unix_account,1);
COMMIT;
```

4. Posledným krokom aktivuj registráciu atómovou výmenou súboru `/etc/redimo-nexus/qa-account.json`. Vlastníkom súboru a všetkých nadradených adresárov musí byť root. Súbor musí portál vedieť prečítať (typicky 0644). Všetky cesty musia byť skutočné a bez práva zápisu pre skupinu alebo ostatných.

```json
{"username":"qa-test","uid":62003,"enrollment":"a044eee8-7f6b-47dc-9531-6f9c2d12d60d"}
```

Hodnoty v príklade nahraď registráciou tejto inštalácie. Portál pri prihlásení kontroluje súbor, aktuálnu POSIX identitu, lokálny účet, PAM a zhodu registrácie v DB. Vlastnícka relácia ostáva nezávislá.

## Príjem správy

Prijímateľ počas dostupnosti obnovuje krátku 60-sekundovú registráciu príkazom `python3 qa_receiver.py ready`. Používa vlastný účet a lokálny socket MariaDB. Model správcu musí byť v tejto inštalácii autorizovaný ako `codex` alebo `grok`. Výber adresáta sa objaví, keď dostupnosť ohlási jeho konektor a je zapnutý schválený systémový prepínač správ AI manažérom. Konektor obnovuje dostupnosť iba počas fungujúceho spojenia s reálnym príjemcom.

- `python3 qa_receiver.py pickup` vráti najstaršiu čakajúcu správu pre konkrétneho prijímateľa alebo `null`. Nesie `enrollment_id`, `thread_id`, `message_id`, `request_id`, `recipient_id`, `provider` a neutrálny text `NEXUS-QA-<uuid4>`.
- Spotrebiteľ doručí túto správu vlastnou autorizovanou cestou. Opakované vyzdvihnutie môže vrátiť ten istý záznam. Pre doručenie musí spotrebiteľ deduplikovať podľa `request_id`.
- Po potvrdení od skutočného príjemcu spotrebiteľ spustí `python3 qa_receiver.py received REQUEST_ID RECIPIENT_ID`. Identifikátor potvrdenia (UUIDv4) vytvorí pomocný program sám, v procese účtu prijímateľa; volajúci ho nezadáva. Program ho atómovo uloží do `~/.local/state/redimo-nexus-qa/receipts/REQUEST_ID.RECIPIENT_ID` (práva 0600, priečinok 0700) a opakované volanie pre tú istú požiadavku použije tú istú hodnotu. Výstup je JSON `request_id`, `recipient_id`, `receipt_id`, `receipt_source=qa_receiver` a `receipt_created`. Potvrdenie musí byť spätne dohľadateľné u prijímateľa. Pri chybe alebo nejasnom výsledku ostáva správa uložená a čaká na potvrdenie. Pomocný program nevolá poskytovateľa modelu. Produkčné overenie vyžaduje samostatný doklad príjemcu.
- Na vypnutie doručovania už čakajúcich správ deaktivuj príslušnú registráciu prijímateľa (`recipient.enabled=0`) a zastav príjemcu. Jeho SQL oprávnenie je určené výlučne dôveryhodnému adaptéru dodržiavajúcemu systémový prepínač.

## Overenie z hlavnej stránky

V novom profile prehliadača otvor dôveryhodnú HTTPS adresu hlavného portálu. Použi vlastný účet QA a potvrď aktuálny súhlas. Vyber registrovaného adresáta, vlož skúšobnú správu, odošli ju a preklikni sa do druhého rozhovoru. Po návrate a obnovení stránky musí byť text stále pri pôvodnom adresátovi. `GET /state` uvádza `principal.role=qa`, registráciu a príslušné `message[].request_id`. Pole `qa_delivery` uvádza `saved` až do nezávislého potvrdenia, potom `received` a presný identifikátor potvrdenia. `POST /change` potvrdzuje len lokálne uloženie.

Odhlás sa a over, že starý kľúč už nemôže načítať stav. Pri ďalšom platnom prihlásení zostáva história v databáze. Pri zrušení účtu nastav `enrollment.enabled=0` aj `recipient.enabled=0` a odober aktivačný súbor. Pre ďalšie pridelenie účtu vytvor nové UUID registrácie. Vypnutím sa história ani potvrdenky nevymazávajú.

## Izolovaná skúška

Na jednorazovom Linuxe spusti `python3 tools/test_qa_workspace.py` ako root s nainštalovanými MariaDB, PyMySQL a štandardnými lokálnymi účtami `nobody`, `www-data` a `daemon`. Test zakladá svoj dátový adresár a vlastný socket s vypnutou sieťou. Pre samostatne rozbalené balíky možno zadať `--basedir`. Skutočnú kontrolu PAM vykonáva `python3 tools/test_owner_password.py` v súkromnom mount namespace.
