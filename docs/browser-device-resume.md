# Návrat po reštarte v otvorenej karte

Pri priamom prístupe cez vyhradené DNS meno a vlastný dôveryhodný certifikát môže vlastník pri zadávaní osobného kódu zaškrtnúť **Povoliť návrat po reštarte iba v tejto otvorenej karte**. Voľba je predvolene vypnutá. Prehliadač vytvorí neexportovateľný podpisovací kľúč P-256 v premennej otvorenej stránky. Nexus neukladá kľúč ani obnovovaciu reláciu na disk, do IndexedDB, localStorage či sessionStorage. Funkcia funguje aj so zakázaným IndexedDB. Webová aplikácia nemá kontrolu nad odkladacím priestorom systému, hibernáciou alebo diagnostickými výpismi prehliadača. Ak sa vyžaduje absolútna fyzická ochrana pamäte, túto voľbu nechaj vypnutú a riaď sa politikou koncového zariadenia.

Server overí osobný kód a podpis aktuálnej výzvy. V miestnej DB eviduje verejný odtlačok kľúča, identitu vlastníka, inštaláciu, certifikát a koniec platnosti. Po reštarte sa vráť do stále otvorenej karty. Pri najbližšom overení prístupu karta podpíše novú 90-sekundovú výzvu a služba skontroluje väzbu na toho istého vlastníka aj platnosť súhlasu. Platnosť oprávnenia karty je najviac osem hodín od osobného párovania; návratom sa nepredlžuje. Pôvodný krátkodobý bearer po reštarte služby neplatí. Nexus automaticky neopakuje predchádzajúci pracovný zápis.

Po obnovení stránky, zatvorení karty, odpojení používateľa alebo vypršaní oprávnenia spáruj kartu novým osobným kódom. Pri opustení dokumentu aplikácia zahodí kľúč a pokúsi sa odvolať zodpovedajúce oprávnenie na serveri. Pri náhlom páde prehliadača oprávnenie na serveri vyprší najneskôr po ôsmich hodinách. Po skončení platnosti sa verejný záznam prestane používať a pri ďalšom zápise zariadenia sa vyčistí. **Odpojiť prehliadač** odvolá prístup prihlásenej karty. Príkaz `nexus-pripojit revoke` na osobnej konzole Ubuntu odvolá všetky karty vlastníka.

## Prvá karta po poverenej inštalácii z Windows

V karte ktorú otvoril inštalátor zvoľ **Skopírovať verejný údaj tejto karty**. V otvorenom inštalátore klikni na **Schváliť prvú kartu…** a údaj vlož cez Ctrl+V. Porovnaj značku v oboch oknách a pri zhode stlač **Značka sa zhoduje – schváliť**. Kartu ponechaj otvorenú. Po potvrdení serverom prehliadač preukáže vlastníctvo jej súkromného kľúča a zobrazí osobné rozhodnutie o riziku.

Údaj obsahuje číslo konkrétnej krátkodobej žiadosti a celý odtlačok verejného kľúča. Pri inej značke alebo expirácii skopíruj aktuálny údaj zo správnej karty. Tento spôsob potrebuje už udelené správcovské oprávnenie na overenom SSH spojení a použiteľnú prvú žiadosť novej inštalácie. Pri jeho nedostupnosti môže vlastník použiť svoj osobný kód z Ubuntu.

## Hranice prevádzky a vydania

- Pri zmene verejného certifikátu, vlastníka alebo inštancie je potrebné nové osobné párovanie. Platí to aj pri legitímnej obnove certifikátu s rovnakým DNS menom. Pri uzavretom trezore najprv obnov dostupnosť existujúceho dôveryhodného HTTPS podľa návodu k trezoru.
- Štandardný Windows relay používa zdieľaný loopback pôvod a overuje odtlačok dočasného certifikátu. Táto cesta si ponecháva osobný kód. Po reštarte môže server vytvoriť nový dočasný certifikát; odčítaj aktuálny verejný spojovací údaj z dôveryhodnej konzoly a otvor spojenie riadnym spúšťačom. Varovanie certifikátu nepreskakuj.
- Pri už používanej starej inštalácii ani pri predchádzajúcej karte nemožno spätne získať nezachovaný súkromný kľúč. Prvé, osobne schválené párovanie sa vykoná na vydaní s touto funkciou.
- Pri čistej inštalácii sa aditívne údaje pre verejné odtlačky vytvoria cez existujúci krok `init-owner-db.sh` a verziovaný `browser-first.sql`. Pre aktualizáciu existujúcej inštalácie treba samostatne schváliť presný manifest a schému. Brána určená výhradne pre vizuálne zmeny túto aktualizáciu nepokrýva.
