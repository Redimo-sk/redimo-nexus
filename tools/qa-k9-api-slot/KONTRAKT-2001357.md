# 2001357 – samostatný agent účtu K9

Základ je `92fd8d29`. Novú koncovú jednotku čísluje integrátor. Návrh nerozširuje práva na projekt, členstvo vo vlákne ani zoznam manažérov.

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

## Konzola a GrokBot

Čítací pohľad `owner_k9_api_slots` v roli `nexus_owner_console` má polia `instance_uuid, provider_key, access_method, account_id, account_generation, agent_id, connection_id, connection_generation, state, is_current, is_active`. Stav `ready` patrí iba presnej platnej väzbe. Na výber treba zhodu inštancie, oboch generácií, agenta, spojenia a oprávneného rozsahu. Účet K9 nenahrádza väzbu bota na vlákno, poverenie na prácu ani aktuálny súhlas. Prístup do projektu alebo prideľovanie úloh musí naďalej autorizovať ich príslušný vlastník. Tieto pohľady neobsahujú kľúč, referenciu na trezor, meno, osobný popis ani prihlasovacie údaje.
