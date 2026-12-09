# Univerzálny prvok limitov v Studiu

Prvok zobrazuje autorizovaný výstup aktuálnej inštancie. V prehľade ekosystému a v prehľade pripravenosti agentov prijme úplnú snímku v poli `provider_limits`. Ak staršia odpoveď prehľadu toto pole nemá, prehľad ekosystému načíta existujúci lokálny stav terminálu. Pole napríklad `claude_limits` môže niesť samostatnú snímku. V sprievodcovi sa rovnaký prvok napĺňa z už získaného stavu terminálu. Neodvodzuje kvótu z readiness, mena manažéra ani obsahu konverzácie. Načítanie poskytovateľa, práva a obnovenie údajov vlastní producent. Komponent nepozná adresu monitora, trezoru ani DB.

```js
import {defineProviderLimitElement} from './provider-limits.js';
defineProviderLimitElement();
const panel = document.createElement('nexus-provider-limits');
container.append(panel);
panel.setResult({provider_limits: authorizedSnapshot});
panel.clear(); // pri odhlásení, zmene držiteľa, chybe prístupu alebo zmene generácie
```

Ak hostiteľ prijíma viac samostatných zdrojov, môže použiť `mountProviderLimitSources(host, options)`. `open(providerId)` vráti rukoväť pre jednu aktuálnu generáciu. `handle.update(sequence, snapshot)` potrebuje rastúce nezáporné číslo, aby oneskorená odpoveď neprepísala novšie údaje. Odpojenie rieši `handle.close()`, zmena vlastníka `clear()` a odstránenie celého pohľadu `destroy()`. Staré rukoväti už nepublikujú. Pri v1 dodá hostiteľ overený stav spojenia funkciou `connectionState(serviceKey)`. Identitu, čerstvosť a oprávnenie každej služby kontroluje producent **pred** odovzdaním. Pre skupinu s členmi od viacerých producentov dodá oprávnený hostiteľ jednu úplnú snímku.

## Nové možnosti v3

Prvok prijíma v1, v2 a [v3](../../foundation/provider-limits-v3.schema.json). Súbory schém v1 a v2 zostali nezmenené. Producent môže naďalej posielať svoju súčasnú verziu. Nové štruktúry posielajte iba spotrebiteľovi podporujúcemu v3. [Príklad](provider-limits-v3.example.json) obsahuje syntetické merania a prípady, keď Nexus hodnotu nezískal pre všetkých 13 katalógových identifikátorov. Niektoré príklady predpokladajú už schválené meranie z konkrétneho zdroja.

| Údaj | Význam na karte |
|---|---|
| `resets_at`, vrátane stavu `reset_only` | Automatická obnova konkrétneho okna. Pri neznámom percente zostáva viditeľná obnova bez grafu. Presný miestny čas s pásmom sa otvorí myšou, dotykom alebo klávesnicou. |
| `context.resets` | Ručné pridelenia. Nula v `available` sa zobrazí. Chýbajúci počet sa nevypočítava zo zoznamu. Vo v3 môže byť zoznam potvrdene prázdny. V detaile sa odlíši od chýbajúceho zoznamu. Záznam môže uviesť aj `granted_at`, `type_label` a `state_label` popri vlastnej expirácii a použiteľnosti. Dátum bez hodiny zostáva dátumom. |
| `capacity` | Samostatne doložený strop s jednotkou a hodnotou. Nezobrazuje sa nulové využitie ani zostávajúca kapacita. |
| `retry_only` | Len doložený najskorší ďalší pokus v `retry_at`. Toto pole nemení zostatok, počet ručných resetov ani okamih obnovy okna. |
| `precision: approximate`, `starts_at` | Zdroj môže označiť približnú hodnotu a doložiť začiatok obdobia. Bez údaja sa ani jedna vlastnosť nepredpokladá. |
| `quantity: used` | Môže zachovať čerpanie nad 100 % alebo nad dodaným stropom. Text vypíše skutočnú hodnotu. Bar končí na svojej obrazovej stupnici. Zostávajúce percento nesmie prekročiť 100. |
| `scope.kind: organization` | Doložená organizačná kvóta s identifikátorom fondu, referenciou a aspoň jedným výslovne potvrdeným oprávneným členom. Zostáva označená ako organizačná. Nepripisuje sa osobnej spotrebe ani spoločnému predplatnému bez ďalšieho dôkazu. |

Pripojenia so stavom `connected`, ktoré dodali iba stavové okno, majú vlastnú kompaktnú kartu na pôvodnom mieste a viditeľný riadok platby. Odpojené alebo neoprávnené služby sa neponúkajú. Pri strate alebo zmene účtu treba starý výsledok zrušiť. Produkčné dátumy plynú podľa miestnych hodín. Zastavené hodiny používa iba samostatná syntetická ukážka.

## Ďalšia platba na každej karte

Každá zobrazená služba má riadok **Ďalšia platba**, aj keď je kvóta nedostupná. Pre jedno doložené spoločné predplatné je v hlavičke jediný riadok. Údaj o platbe jedného člena možno použiť pre skupinu len vtedy, keď producent doloží rozsah cez `summary_from` a `summary_fields` obsahujúce `facts`. Inak zostáva platba člena v detaile jeho spojenia. Rozhodnutie je vždy viazané na službu, spojenie a aktuálne oprávnenie.

Producent v2 alebo v3 použije existujúce pole `context.facts`. Nasledujúci syntetický príklad zachová presnosť na deň. Čas merania a platnosť určí producent v tom istom kontexte.

```json
[
  {"id":"nexus.billing.status","label":"Stav predplatného","value":"active"},
  {"id":"nexus.billing.next_charge","label":"Ďalšia platba","value":"2030-02-11"}
]
```

| Doložený stav pre vybrané spojenie | Hodnoty faktov | Výsledok v slovenskej karte |
|---|---|---|
| Platba je naplánovaná | `status=active` a `next_charge` s dátumom alebo časom RFC 3339 s pásmom | Dátum na úvodnej obrazovke. Ak zdroj dodá čas, zobrazí sa aj miestny čas a v detaile pásmo. |
| Predplatné trvá, termín nie je dostupný | `status=active` | Dátum platby nezistený. |
| Predplatné trvá, žiadna ďalšia platba nie je naplánovaná | `status=active`, `charge_status=not_scheduled` | Platba nenaplánovaná. |
| Služba doložene nemá predplatné | `status=none` | **bez predplatného** |
| Stav nie je doložený, je nejednoznačný alebo stratil platnosť | Údaje chýbajú, sú zastarané alebo protichodné | Platba nezistená. |

Krátke názvy v tabuľke majú prefix `nexus.billing.`. Každý fakt má v schéme jedinečný identifikátor, názov a textovú hodnotu. Zdroj musí potvrdiť nasledujúce plánované strhnutie. Samotný reset limitu, obnova nároku, expirácia členstva, dátum vystavenia či splatnosti faktúry ani prihlásenie cez API na určenie platby nestačia. Dátum bez hodiny sa prestane uvádzať po skončení zobrazeného miestneho dňa alebo po skoršom skončení platnosti zdroja. Karta neposúva uplynutý dátum o ďalší mesiac. Pri neznámom časovom pásme sa k dátumu nedopĺňa čas. Producent musí nastaviť `valid_until` podľa životnosti svojho fakturačného dôkazu. Nová úplná snímka nahradí starý plán aj jeho platobné údaje.

V1 sa nemení. Pri autorizovanom odpočte bez fakturačných faktov karta zobrazí „nezistená“. Pri starom zdroji bez doloženej väzby na konkrétny účet musí hostiteľ najprv určiť, či spojenie patrí do tohto pohľadu.

## Overenie u poskytovateľa

Ak pre oprávnené pripojenie chýba aktuálne meranie, karta rozlíši nejednoznačný profil, uplynutú platnosť, nedostupnosť zdroja a chýbajúcu hodnotu v Nexuse. Keď katalóg obsahuje návod pre tú istú službu a režim, zobrazí príkaz alebo cestu v aplikácii a odkaz na verejný manuál. Hodnota ani oprávnenie používateľa sa z návodu neodvodzujú. Karta sama nevolá poskytovateľa. Príkazy sú text na čítanie. Odkazy sa otvárajú výhradne na výslovnú voľbu používateľa bez odoslania adresy inštancie.

Producent môže v2/v3 doplniť textové fakty `nexus.readout.state` (hodnoty `manual_only`, `permission_required`, `not_yet_read` alebo `reader_error`), `nexus.readout.location` (overený príkaz či cesta v aplikácii) a `nexus.readout.role` (potrebná rola). Ich rozsah a platnosť patria aktuálnemu kontextu služby. Nedopĺňajte stav podľa úspešného prihlásenia, podľa samotnej existencie manuálu ani podľa chýbajúceho čísla. Tieto texty karta nikdy nepoužíva ako adresy či spustiteľné príkazy. Cesty v katalógu sú len na čítanie a neprezrádzajú žiadny účet.

## Súbežné výsledky z prehľadu a terminálu

Pole `provider_limits` v oprávnenom prehľade vlastníka znamená úplný výsledok. Platí to aj pre prázdny zoznam. Ak má prehľad údaj iba pre jedného providera, použije napríklad `grok_limits`. Hostiteľ v rovnakej relácii môže doplniť `claude_limits` zo svojho existujúceho výsledku `/terminal/status`. Každý producent zodpovedá iba za svoje vybrané spojenia. Pre rovnakého providera má prednosť výslovný výsledok prehľadu vlastníka vrátane prázdneho či neplatného výsledku. Úplný agregát z inej obrazovky sa nerozdeľuje. Pri zmene relácie alebo zamietnutí oprávnenia sa údaje skryjú. Pri výpadku terminálu môže zostať zobrazený čerstvý výsledok samotného prehľadu vlastníka.
