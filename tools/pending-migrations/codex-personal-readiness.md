# Osobný Codex po reštarte konzoly (R352 / 2000367)

Rozširujúca jednotka `foundation/codex-personal-readiness.sql` pridáva jedinú procedúru `owner_codex_readiness(op, connection_id)`. Existujúcim tabuľkám nemení štruktúru. Právo EXECUTE dostáva iba existujúca rola konzoly. Overenie reportéra vyžaduje aj rovnaké lokálne databázové prihlásenie ako pri vzniku spojenia.

Integrátor pridelí vo výslednej vetve voľné číslo migrácie a obnoví zoznam balíka aj odtlačky. Predchádzajúce registrované jednotky ostávajú bez zmeny. V posudzovanom strome použite existujúci nástroj `tools/schema_manifest.py add codex-personal-readiness.sql --kind expand --rerunnable --rollback "Keep additive routine while previous application is restored"`. Poradie je migrácia, kontrola práva EXECUTE, spoločná konzola. Ak držiteľ výberu nedokáže pri štarte zneplatniť starý report Codexu, spustenie sa preruší. Žiadny náhradný výber ani implicitné odvolanie nie je prípustné.

`suspend` zachováva vybrané spojenie i platnosť pridelenia, ruší jeho vydané/aktívne pracovné prenájmy a zneplatňuje staré potvrdenie pripravenosti. `revoke` odpojí iba presne vybraný identifikátor. Ani jedna operácia nečíta údaje klienta, nepredlžuje platnosť a neprihlasuje používateľa. Pripravenosť, osobná registrácia, doručenie a odpoveď majú samostatné doklady.

## Rozhranie konzoly a správcu PTY

1. Starý vstup `/provider` bez adresného profilu sprístupní `profile_endpoint=/codex-profile` a `native_status=unverified`. Konzola zobrazí voľbu **Osobný účet**. Nevyberá prvú registráciu a neodosiela automatický login. Pre historické pridelenie readiness je k dispozícii výslovný `disconnect` s presným `connection_id`. Osobné odvolanie patrí do `POST /codex-profile` s `action=withdraw`, `generation`, `confirm=true`.
2. Webové rozhranie získa UID zo spárovaného prístupu. Pre adresnú akciu `status` alebo `launch_login` už pozná generáciu vybranú používateľom. Riadok vlastníka určí zodpovedajúce `profile_id`. PTY pri skutočnom pripojení opätovne overí `(uid, generation, profile_id, command)`. Žiadosť klienta nemôže dodať vlastnú cestu ani zameniť identifikátor účtu za readiness UUID.
3. Správca PTY potvrdí v spoločnej revízii väzbu zásuvky na UID, kontrolu protistrany, odmietnutie nejednoznačných rámcov a pevný príkaz pre konkrétne adresáre. Spoločný PTY sa týmto príspevkom nemení. Procesom s rovnakým UID samotné práva 0700 neposkytujú vzájomnú izoláciu.
4. Výhradne po signále vykonávateľa a po poslednom plánovanom nasadení sa vlastník raz prihlási v oficiálnej aplikácii. Vykonávateľ potom s rovnakou generáciou overí `status` pred a po kontrolovanom reštarte služby a po štarte systému s odlišným boot ID. Zaznamená iba výsledné stavy, rovnosť referencií a zmenu boot ID. Bez modelového hovoru, nového účtu, opakovaného prihlásenia či odvolania osobného profilu. Pri neúspechu zachovať `unverified` a vzorku etapových stavov.

## Izolovaná skúška

V samostatnom Linuxe s lokálnou MariaDB spustite `bash tools/test-manager-bootstrap.sh codex-personal-restart` a `bash tools/test-manager-bootstrap.sh codex-dispatch-regression`. Prvá skúška používa dočasné adresáre, dve netajné značky a náhradu výlučne pre odpoveď natívneho príkazu. Druhá preveruje riadenie pracovných úloh so syntetickým odosielaním. Ani jedna nepreukazuje dve živé prihlásenia alebo G6 po štarte OS.
