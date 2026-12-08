# Kompaktné limity a resety

Spoločná karta číta pôvodnú snímku v1 aj novú [schému v2](../../foundation/provider-limits-v2.schema.json). [Príklad](provider-limits-v2.example.json) obsahuje iba syntetické dáta. Režimy a názvy plánov v ukážke neopisujú nároky skutočných účtov.

## Čo používateľ vidí

Karta zobrazuje jedno doložené predplatné so všetkými jeho pripojenými agentmi. Služba bez potvrdeného spoločného predplatného má vlastnú kartu podľa spojenia a služby. Na úvodnej obrazovke sú namerané okná, jednotky, čerpanie alebo zostatok, najbližšia obnova, doložené údaje o pláne a dostupné resety. Dôveryhodná nula zostáva číslom. Okná bez aktuálnych údajov a nepripojené služby nezaberajú riadok. Samostatnú kartu môže vytvoriť aj platný údaj o nečíselnej službe alebo pláne. Pri úplne prázdnom výbere sa zobrazí jedna správa. Podrobnosti o modeli môžu mať vlastnú menovku a ďalšie merané okná.

Obnova okna sa zobrazuje relatívne. Pri prejdení myšou, zaostrení klávesnicou alebo dotyku sa zobrazí presný miestny čas s pásmom. Počet dostupných resetov používateľa je samostatný prvok. Jeho detail zobrazí dodané položky, ich expirácie, použiteľnosť a okná, ktoré reset uvoľní. Dátum bez času ostáva dátumom. Ak je potvrdený iba počet, karta nevymýšľa dátum ani počet položiek. Po vypršaní jedného prideleného resetu skryje pôvodný súčet až do nového merania. Escape alebo dotyk mimo detail zatvorí.

## Údaje poskytovateľa

Základná identita, rozsah dôkazu, jednotky a pravidlá platnosti zostávajú rovnaké ako vo v1. V2 vyžaduje na každej službe `connection_state`. Zobrazuje iba `connected`. V1 naďalej predpokladá autorizovaný aktuálny pohľad od producenta. Explicitne odpojené, neznáme a zastarané položky nepridávajú na kartu údaje. V2 podporuje aj prázdny zoznam okien. Nevyžaduje žiadne predvolené okno pre Codex či iného poskytovateľa.

* Každé okno má stabilné ID. Voliteľné `group_label` pomenúva napríklad skupinu modelov. Ak sa overil iba čas obnovy, použite `reset_only` s rozsahom dôkazu, časom merania, platnosťou a `resets_at`. Toto okno nemá percento ani graf.
* Voliteľný `context` patrí presne spojeniu a službe na danom riadku. Nesie `connection_id`, nepriehľadný `evidence_ref`, `measured_at` a exkluzívny koniec platnosti `valid_until`. Po zmene pripojenia alebo účtu sa predchádzajúci kontext nesmie preniesť. Ak majú viaceré údaje rôzne lehoty, použite najskoršiu platnosť alebo odošlite novú snímku pri každej zmene.
* Do `plan` patria doložené meno, dátumy začatia, obnovy, konca alebo zmeny plánu. Hodnota `previous_name` vyžaduje nové meno aj dátum zmeny. Pri dátume bez času dodržte YYYY-MM-DD. Producent musí nastaviť platnosť tak, aby ju neprekročil ani pri neznámej hodine konca. Presný čas konca plánu ukončí zobrazenie jeho starších údajov.
* `resets.available` je zistený počet resetov, `usable_now` je samostatne doložený počet práve použiteľných. Každý záznam `entries` má stabilné ID a názov. Môže obsahovať počet, presné `expires_at` alebo kalendárne `expires_on`, dostupnosť a zoznam uvoľnených okien. Nepredpokladajte jeden reset pre každú položku bez uvedeného množstva. Resety sa nikdy nesčítavajú naprieč účtami.
* `source_label` je bezpečný popis zdroja, `state` doložený stav a `facts` sú ďalšie potvrdené údaje služby. Každý fakt má ID, názov, skalárnu hodnotu a voliteľnú jednotku pre číslo. Primárne fakty sú viditeľné hneď. Iba výslovne označené doplnkové fakty (`secondary: true`) patria pod rozbalenie. Nekopírujte e-maily, hostiteľské mená, históriu, tokeny ani surové odpovede.
* Pri zmene predplatného producent nahradí **celú** autorizovanú snímku. Neplatné alebo odpadnuté polia sa vynechajú. Spoločný komponent nepripája nové polia k starej karte. Klient môže zapojiť odber cez `mountProviderLimits(host, initial, {subscribe})`. Funkcia `subscribe(update)` pripojí lokálny zdroj zmien a vráti funkciu na zrušenie odberu. Zlyhanie producenta očistí pohľad volaním `update(null)`. Pri odchode zo stránky treba zavolať `destroy()`. Ak existujúci hostiteľ už spracúva udalosti, ostáva použiteľné pôvodné `widget.update(snapshot)`.

Komponent sám nekontaktuje monitor ani poskytovateľa. Bez dodania rozšíreného kontextu nevzniknú z v1 mená plánov ani pridelené resety. Živý odpočet a pripojenie zdroja patria príslušnému providerovému chatu.

Registračné účty, spoločné predplatné a spotrebu členov opisuje [návod pre zoskupovanie](SUBSCRIPTIONS.sk.md).
