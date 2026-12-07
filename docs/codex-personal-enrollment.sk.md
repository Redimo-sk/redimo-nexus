# Osobné pripojenia Codexu

Návrh pridáva lokálnu evidenciu osobných profilov a stav prihlásenia v originálnom Codexe. Pripojenie možno vytvoriť pred prvou úlohou. Tá istá osoba môže mať viac profilov. Projektové členstvo, pridelenie, kvóta, súhlas s odoslaním a pravidlá vykonania práce sa kontrolujú osobitne. Staršie dočasné prihlásenia zostávajú v pôvodnom režime.

## Sprievodca

Oprávnená relácia po súhlase volá `POST /codex-profile`. Server odvodí osobné UID z relácie.

| Akcia | Povinné ďalšie polia | Výsledok |
|---|---|---|
| list | žiadne | Registrácie prihlásenej osoby podľa času vzniku |
| enroll | request_id (UUID), confirm=true | Nová generation a profile_id; opakovanie rovnakého request_id nemení stav |
| launch_login, launch_logout | generation, request_id, confirm=true | Otvoriť osobitné okno cez workspace_id a workspace |
| open_login, open_logout | generation, confirm=true | Celý príkaz pre pôvodný osobný terminál ako terminal_command |
| status | generation | enrollment a samostatné native_status |
| withdraw | generation, confirm=true | Trvalé odvolanie presne tejto registrácie v Nexuse |

Pri kliknutí na prihlásenie použije UI `launch_login`, prevezme vrátený stav a zobrazí okno `workspace_id` s účelom `codex_account` v tej istej karte. Pôvodný Cockpit overí Ubuntu reláciu. Pri pripojení PTY sa znova overí registrácia a osobný tmux dostane pevný príkaz so samostatnými argumentmi pre tento profil. Existujúci shell nedostáva text ani klávesy. Ak osobný terminál nie je dostupný, `open_login` poskytne celý príkaz na ručné otvorenie v osobnom Ubuntu termináli. Odhlásenie v CLI a odvolanie v Nexuse majú samostatné účinky. Po odvolaní ostáva dostupný príkaz osobného odhlásenia.

`native_status=signed_in` potvrdzuje lokálny stav z oficiálneho Codexu v profile konkrétnej registrácie. Nezakladá mandát na modelové volania. Pri chýbajúcom komponente zostáva `unverified`. Pri náhrade účtu používateľ zaregistruje nový profil a výslovne odvolá pôvodný. Stav jednej registrácie nemení druhú.

## Prevádzkové predpoklady

Správca pred aktiváciou overí a schváli vhodné trvalé lokálne úložisko a pravidlá jeho ochrany, uchovávania a obnovy. Nexus poverenia nečíta, nekopíruje ani nezálohuje. Ochranu a prípustnosť infraštruktúrnych záloh určí príslušný správca podľa schválenej politiky. Následne pripraví `/var/lib/redimo-nexus-personal` (root, 0755) a `<číselné UID>` v ňom (vlastník príslušný používateľ, 0700). Potrebný je pripnutý Codex a existujúci autorizovaný osobný terminálový socket. Na čistej inštalácii pripraví voľba `--with-terminal` pomocníka `/usr/lib/redimo-nexus/attach-personal-terminal.py` z overeného balíka ako súbor root:root s právami 0644. Pri aktualizácii správca cez schválený plán zmeny overí pôvodný odtlačok, zachová bod obnovy a nasadí pomocníka zo zhodného vydania spolu so službou. Inštalátor odmietne sám prepísať odlišný pomocník. Do overenia riadeného prechodu ostáva pôvodná inštalácia v prevádzke.

## Databáza pri inštalácii a aktualizácii

Jednotka 0062 je v distribučnom registri hneď za vydanou jednotkou 0061. Predchádzajúci register overí správca príkazom `nexus_migrate.py check --previous` s cestou k jeho manifestu. Pri bežnej čistej inštalácii spustí `init-owner-db.sh` spoločný migračný nástroj. Pri aktualizácii použije správca existujúcu riadenú bránu `nexus_upgrade.py` s plánom, overenou zálohou a kontrolou stavu registra po aplikovaní. Jednotka 0062 vytvorí prázdnu evidenciu, záznamy klasifikácie a udelí roli vlastníckej konzoly vykonanie jednej procedúry. Pri návrate aplikácie treba zachovať existujúce registrácie vrátane odvolaní.

Nová evidencia viacerých účtov sa sama nepremietne do výberu práce pre L0+. Pred doručením konkrétnej úlohy má príslušný adaptér overiť výslovne zvolenú generáciu, aktuálne projektové oprávnenia a platné pridelenie. Táto zmena neaktivuje odosielanie cez nový profil.
