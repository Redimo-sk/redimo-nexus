# 2001357 – samostatný agent účtu K9

Základ je `92fd8d29`. Doplnok jednotky `0095` používa rozhranie K9 2001367 verzie `7687c53c`. Do registra ho zaraďuje integrátor pred 0096. Návrh nerozširuje práva na projekt, členstvo vo vlákne ani zoznam manažérov.

## Volanie pre 2001358

V jednej existujúcej transakcii K9 s vypnutým autocommitom a s rovnakým držaným zámkom účtu volať

```sql
CALL k9_api_slot_bind(account_id, account_generation, provider, access_method, vault_cluster_uuid, new_connection_uuid, consent_request_id);
CALL k9_api_slot_release(account_id, account_generation, connection_id);
```

Ide o dve alternatívy. Prvý príkaz vracia jeden riadok `bound, agent_id, connection_id, connection_generation`. Číselná generácia pripojenia sa získava z `readiness_connection`, generácia kľúča z `k9_account`. ID klastra pochádza zo skutočného miestneho trezora držaného brokerom. Nové CID navrhuje broker, rozhodujúce je CID v odpovedi. Pri opakovaní sa vracia pôvodné. Procedúra sama vloží aj `k9_connection`. Druhý INSERT je chyba. Pri xAI sa používa výlučne CID vopred vydaného oprávnenia 0077. Ak taký cieľ chýba, `bound=0` a ostatné polia sú NULL.

- Pri ukladaní volať po úspešnom zápise do trezora a po zmene záznamu na `key_saved` vrátane verzie KV. Pri rotácii najskôr označiť starú väzbu ako `superseded`, potom aktualizovať generáciu, model, verziu KV a vynulovať overenie. Nikdy nežiadať dopredu ďalšiu generáciu. Pri úspešnom naviazaní broker nastaví `access_granted_at`. Pri odloženej väzbe ho nechá prázdne.
- Siedmy parameter je pri `store` a `rotate` presné ID práve vykonaného zápisu K9, teda `rid` pri ukladaní do trezora. Tento zápis je pri volaní ešte `pending`. V tej istej transakcii ho K9 dokončí cez `finish` s odpoveďou `key_saved`. Po neúspešnej rotácii môže byť viac nedokončených súhlasov na rovnakú generáciu. Nikdy nevyberať podľa času ani poradia.
- Pri neskoršom výslovnom pripojení uloženého účtu musí K9 odovzdať výlučne `request_id` jediného dokončeného zápisu pre toto konto a generáciu. Vyžaduje sa zhoda `k9_consent` s `k9_request` cez request_id, účet a akciu, súhlas s poskytovateľom, metódou, aktuálnou generáciou a vlastníkom. Záznam `done` musí mať odpoveď s rovnakým account_id, generation a stavom `key_saved`. Pri dôkaznej medzere, dvoch dokončených zápisoch alebo samotných `pending` pripojenie neuskutočniť. Neposielať ID požiadavky `verify` ako súhlas.
- Starší uložený účet bez väzby môže pripojiť iba oprávnený držiteľ po výslovnej voľbe konkrétneho účtu. Platí pre `key_saved`, `failed` aj `ready`. Bez ďalšieho zadávania tajomstva. Pred novým overením nesmie byť staré `ready` prijaté ako nová pripravenosť. Žiadne dopĺňanie pri štarte, čítaní zoznamu alebo v migrácii.
- Pri odstránení najprv označiť účet aj aktívnu väzbu ako `removed`. Pre presné odobraté CID volať druhý príkaz. Vracia `released`. Nevolať `readiness_personal_transition(...,NULL)` pre nového agenta. Samostatný účet ostáva v histórii s nedostupným agentom.
- Pri konflikte transakciu vrátiť ako celok. SQL nemá COMMIT. Nezachytávať chybu prechodom na inú metódu, účet, predplatné alebo identitu. Staré existujúce manažérske väzby nerozširovať. Na zmenu existujúcej aktívnej osobnej väzby treba osobitné rozhodnutie.

## Výslovný súhlas s identitou xAI

Volania sú dostupné len pre rolu `nexus_k9`. Presný text, verziu, jazyk a SHA-256 samostatnej vety overí broker podľa aktuálneho znenia. Iný text alebo neplatné potvrdenie nesmie viesť k volaniu procedúry. SQL overuje tvar metadát, zhodu účtu, inštancie, vlastníka, žiadostí a súhlasu. Nemá autoritu na určenie aktuálneho znenia. Vstupný aktér musí presne zodpovedať principal vlastníka aj súhlasu a zmestiť sa do `identity.approved_by` s limitom 120 znakov. Dlhší vstup sa odmietne bez skrátenia.

```sql
CALL k9_xai_slot_approve(acct, gen, consent_rid, approval_rid, actor_arg, sentence_version, sentence_lang, sentence_sha256);
CALL k9_xai_slot_issue(acct, gen, consent_rid, approval_rid, proposed_cid);
CALL k9_api_slot_bind(acct, gen, 'grok', 'xai_vault_api', cluster_uuid, proposed_cid, consent_rid);
```

1. Pri výslovnom potvrdení zavolá broker v prvej transakcii po zápise súhlasu iba `approve`. Očakáva `approved=1`. Oba RID sú totožné s pending žiadosťou store alebo rotate. Účet je pri store ešte storing, pri rotate má doterajšiu generáciu a `gen` označuje nasledujúcu. Evidencia súhlasu sama nevytvorí cieľ.
2. V druhej transakcii po úspešnom zápise do trezora a po aktualizácii účtu zavolá broker `issue`, potom `bind` a dokončí žiadosť. Očakáva `issued=1` s CID a `bound=1` s rovnakým CID. Odlišné výsledky sú konflikt. Bez schválenia nevznikne žiaden nový cieľ. Chýbajúci záznam vracia `issued=0` a prázdne CID. Odvolaný vlastník, zmena výberu, neskorý pokus, nesprávna generácia alebo nedostupný cieľ zastavia operáciu. Broker pri chybe vždy vráti celú transakciu. Ak už bol kľúč zapísaný do trezora, dokončí uloženie samostatne bez vydania alebo naviazania cieľa.
3. Neskorší connect používa všetky tri volania v jednej transakcii. `approval_rid` je nová, ešte neukončená žiadosť connect. `consent_rid` je jediná preukázaná úspešná žiadosť uloženia príslušnej generácie. Žiada sa opätovné výslovné potvrdenie identity. Staré schválenie dokončenej žiadosti nikdy nevytvorí nový cieľ. Akcia vyžaduje rozšírenie `k9_request.action` v jednotke 0096.
4. Výber vyžaduje platný cieľ podľa 0077 a Grok v prvom vlákne. Zariadenie služby môže slúžiť viacerým účtom. Identita, pracovník, aplikácia, miesto, účtovanie a história patria jedinému účtu. Každá viazaná generácia má nové CID. Pri rotácii sa použije len pôvodný pracovník s preukázaným pôvodom a posledným nezmeneným výberom. Staršia väzba môže pochádzať aj zo vzdialenejšej generácie, ak bola označená superseded a neexistuje novšia väzba. Cudzí vydavateľ 0077 si ponecháva vlastníctvo svojich objektov. Po prvom vlastnom vydaní nemožno účet prepnúť na cudzie vydanie ani v ďalšej generácii.
5. Pri odstránení s väzbou platí presné aktuálne CID. **Ak odstránená generácia nemá vlastné CID**, broker po označení účtu ako removed zavolá `CALL k9_api_slot_release(acct, gen, NULL)`. Generácia musí byť práve odstránená. Pri online väzbe, inej generácii, zmene výberu alebo cudzom pôvode procedúra hlási `k9_slot_release_conflict`. Ak nikdy nevznikla väzba ani vydaný objekt, výsledok je `released=1` bez zmeny údajov. Samotné schválenie z prvej transakcie zostane v histórii. Ak existuje novšie vlastné vydanie bez väzby, rozhoduje jeho najvyššia generácia. Chýbajúci pôvod, cudzí výber alebo novší cudzí cieľ vedú k odmietnutiu. Aj pri prvom vydaní bez väzby sa použije rovnaké vyradenie s kontrolou predplatného. Ak predchádzajúca vlastná väzba zostala superseded a neexistuje novšie vydanie, procedúra overí jej pôvod aj výber a vyradí príslušné objekty. Existujúce predplatné sa zamkne a zostane aktívne, kým ho využíva ďalšie aktívne miesto. Pri vyradení sa identita a pracovník zachovajú pre históriu, ich stav je retired. Vymaže sa iba operatívny výber. Stĺpce pohľadu `k9_work_scope` zahŕňajú aj `agent_id` v poradí podľa 0092.
6. Tabuľky `k9_identity_approval` a `k9_xai_issued` majú triedu T3 a uchovanie audit_chain. Bez oprávnenia na priamy zápis pre K9 alebo Konzolu. Obe zahrnúť do evidencie 2000738. Rozsah Z1 vyžaduje samostatné rozhodnutie o pravidle API. Z2 a obsluhu 0096 preberá K9.

## Konzola a GrokBot

Čítací pohľad `owner_k9_api_slots` v roli `nexus_owner_console` má polia `instance_uuid, provider_key, access_method, account_id, account_generation, agent_id, connection_id, connection_generation, state, is_current, is_active`. Stav `ready` patrí iba presnej platnej väzbe. Na výber treba zhodu inštancie, oboch generácií, agenta, spojenia a oprávneného rozsahu. Účet K9 nenahrádza väzbu bota na vlákno, poverenie na prácu ani aktuálny súhlas. Prístup do projektu alebo prideľovanie úloh musí naďalej autorizovať ich príslušný vlastník. Tieto pohľady neobsahujú kľúč, referenciu na trezor, meno, osobný popis ani prihlasovacie údaje.

### Opakovanie rotácie po odmietnutí modelu

Pri hľadaní kolízie so súhlasom inej dokončenej rotácie sa rozlišuje konflikt a stale_model podľa K3. Pri druhom výsledku musí záznam potvrdiť rovnaký účet a pôvodnú generáciu. Obe odmietnutia zostávajú v histórii. Ich vlastný súhlas sa nesmie použiť pre nové priradenie. Nová rotácia vyžaduje novú požiadavku s vlastným súhlasom. Druhý úspech alebo nejednoznačná odpoveď pre rovnakú generáciu naďalej blokuje priradenie.
