# Adresáti správ v konzole vlastníka

V koordinačnom rozhovore môže vlastník vybrať podmnožinu potvrdených manažérov, ktorých účty sú práve pripojené na tomto uzle. Výber nula uloží správu do rozhovoru bez priameho adresáta. Výber dvoch uloží jeden text a prílohy spolu s dvoma lokálnymi doručenkami. Informáciu o prijatí poskytovateľom by musela potvrdiť služba, ktorá správu skutočne prevezme. Voľný text ani prílohy z tohto ovládacieho prvku neopúšťajú uzol. Samostatný postup pre schválené prvé zadanie migrácie má vlastný náhľad a potvrdenie.

## Členstvo v projekte

Založenie projektu vytvorí jeho vlastné vlákno. Výber poskytovateľa v úvodnom sprievodcovi nikoho automaticky nepridá do projektového vlákna. Prepojenie eviduje správca pri schválenej migrácii údajov v miestnej MariaDB.

1. Over identitu vlastníka, zvoleného manažéra, existujúceho agenta, jeho aktívne sedadlo u poskytovateľa a členstvo v konkrétnom projekte. Použi stabilné kľúče z importovanej evidencie.
2. V schválenej administratívnej zmene zavolaj parametrizovanú procedúru `nexus.owner_link_manager_identity(provider_key, agent_key)`. Server skontroluje potvrdenú zostavu, vlastníka, aktivitu agenta a zhodu jeho sedadla s poskytovateľom. Opakovanie rovnakej väzby je bezpečné. Kolízia s inou identitou vyžaduje samostatné schválené zosúladenie.
3. Členstvo dolož v existujúcej evidencii `project_member` so správnym `project_id` a `agent_id`. Ak importované členstvo chýba, pridanie vyžaduje rozhodnutie správcu projektu. Po opätovnom otvorení výberu adresátov sa ukážu len pripojení manažéri, ktorým platí aj táto projektová väzba. Správa členstva zatiaľ nemá vlastný formulár v konzole.

Pri odpojení vybraného správcu pred prijatím novej správy si formulár vyžiada nový výber. Keď sa stratí odpoveď po uložení správy, opakovanie s rovnakým identifikátorom, vláknom, textom, prílohami a rovnakou množinou adresátov vráti pôvodnú doručenku. Prílohy sa znova neuložia.
