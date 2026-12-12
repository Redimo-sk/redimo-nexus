# Registračný účet a spoločné predplatné

Registračný účet má nepriehľadné lokálne ID a zobrazovaný názov povolený v aktuálnom pohľade. V kontexte samostatnej služby ho uvádza pole `registration_account`. Rozdielne plány toho istého účtu ostávajú oddelené. Zhodná e-mailová adresa, názov, suma alebo prihlasovací profil nie sú dôkazom spoločného predplatného.

Na prvej obrazovke je pri každom pripojenom profile riadok „Registračný účet“. Uvádza označenie z overeného zdroja pre zvolené spojenie. Pri chýbajúcom alebo vypršanom potvrdení zobrazuje „Neoverený“. Platnosť potvrdenia účtu určuje čas merania a koniec platnosti jeho kontextu. Skončenie plánu ukončí zobrazovanie jeho limitov. Označenie účtu ostáva viditeľné do vypršania samostatne platného kontextu alebo do zmeny výberu.

Pre potvrdené predplatné uvádza snímka v2 v zozname `subscriptions` vydavateľa, stabilné ID predplatného, registračný účet, zobrazovaný názov, časovo ohraničený odkaz na dôkaz a členstvo agentov. Identitu skupiny tvorí trojica vydavateľ, registračný účet a predplatné. Každý člen obsahuje úplnú adresu služby a stabilnú identitu agenta. Viacerí agenti môžu zdieľať aj jedno spojenie. Člen bez pripojenej služby sa nezobrazí. API ostáva samostatné. Zobrazenie dvakrát nepoužije tú istú službu v rôznych skupinách.

Karta skupiny zobrazuje čísla spoločného okna iba raz. Zdieľané okno musí pokrývať presne doložené spojenia predplatného. Kvóta širšej organizácie ostáva v údajoch spojenia. Odpojenie iného člena samo osebe nerozšíri rozsah spoločnej kvóty. Pre priamo meranú kvótu celého predplatného môže producent doložiť reprezentatívne spojenie cez `summary_from` a vymenovať `summary_windows`. Iba uvedené `summary_fields` tohto spojenia sa smú zobraziť ako spoločný údaj o pláne alebo resetoch. Množstvá rôznych spojení sa nesčítavajú.

V rozkliku sa oddelene zobrazia údaje `members[].usage` s identitou agenta, spojenia, jednotkou, vlastným dôkazom a lehotou platnosti. Môžu byť nulové, ak sa nula zmerala. Ak chýbajú, člen má text „Spotreba nezmeraná“. Merania na úrovni jednotlivého spojenia sú popísané oddelene a nepripisujú sa konkrétnemu agentovi. Agregovaná spotreba sa medzi členov nerozdeľuje. Pri zmene plánu, členstva alebo odpojení producent nahradí celú snímku. Zakázané účty sa nesmú odovzdať komponentu.

## Cena a obnova

Producent v2 alebo v3 odovzdá v časovo platnom poli `context.facts` samostatné fakty s identifikátorom, popisom a hodnotou.

| ID | Význam hodnoty |
| --- | --- |
| `nexus.billing.status` | `active` pri potvrdenom predplatnom alebo výslovné `none` pre službu bez predplatného |
| `nexus.billing.price` | Číslo v hlavnej menovej jednotke. Pole `unit` obsahuje veľké písmená kódu ISO 4217. Nula vyžaduje potvrdenie. |
| `nexus.billing.period` | `P1W`, `P1M`, `P3M`, `P6M` alebo `P1Y` pre doložené obdobie ceny |
| `nexus.billing.next_charge` | Potvrdený dátum alebo okamih ďalšieho strhnutia. Pri zadanom dni sa čas nedopočíta. |
| `nexus.billing.charge_status` | `not_scheduled` pri výslovnom potvrdení, že nie je naplánované strhnutie |

Cena plánu vyžaduje aktívny stav. Kredity, zostatok, predošlá platba a verejný cenník ju neurčujú. Pole `plan.renews_at` nesie obnovu plánu. Obnova okna, udelené ručné resety a ich expirácie sa vyhodnocujú nezávisle. Pri novom pláne sa predošlá snímka nahradí celá.

## Výber držiteľa

Privátna odpoveď pre držiteľa môže vedľa nezmeneného `provider_limits` poslať `provider_agents`. Riadok má úplnú adresu služby, číselnú generáciu spojenia Nexus, `agent_id`, `agent_label`, `measured_at` a `valid_until`. Zoznam vychádza z aktuálneho overeného prihlásenia na vybranom spojení v `owner_readiness_scope`. Generácia privátneho profilu u producenta môže mať iný typ. Jej platnosť musí overiť producent s Konzolou pred zostavením odpovede. Samotné členstvo v predplatnom nedokladá prihlásenie ani výšku spotreby.

Voliteľné `calendar` na takomto riadku patrí len jednoznačnému aktívnemu predplatnému v kalendári držiteľa. Karta uvádza pôvod ceny a obnovy. Prednosť má priamy údaj poskytovateľa. Kalendár sa neuplatní na skupinovú kartu ani API. Dátum v kalendári nikdy neurčuje ďalšie strhnutie. Pri nezhode plánu, generácie alebo účtu sa údaje nesmú prenášať. Verejná štatistika a protokoly nedostávajú identitu účtu.
