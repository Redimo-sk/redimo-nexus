# Spoločné rozhranie limitov Nexusu v1

Revízia dátového rozhrania je `1`. Autoritatívne tvary JSON sú v `provider-limits-v1.schema.json`. Súbor `provider-limits-v1.example.json` obsahuje iba vymyslené vstupy. Referenčné hodiny príkladu ukazujú 15. január 2030 o 10.01 UTC.

## Identita a dôkaz

Jedna snímka patrí jednej oprávnenej lokálnej inštancii a jednému používateľskému pohľadu. Jedinečný kľúč služby je usporiadaná štvorica `[provider_id, connection_id, service_id, access_mode]`. Porovnanie je presné, citlivé na veľkosť písmen. `connection_id` je trvalé nepriehľadné ID lokálneho pripojenia. Pri zmene účtu alebo neoverenej väzbe použije vlastník novú generáciu/ID. Meno agenta, cesta profilu ani provider nie sú identifikátor spojenia. Stabilný `service_id` prideľuje príslušný providerový adaptér. `subscription`, `api` a `other` majú samostatné riadky. Každé okno má stabilný `window_id` v rámci služby. Na rozlíšenie súčasných okien, modelov či metrík používajte vlastné ID. Mená a poradie smie adaptér meniť.

Pre tvrdenie typu `measured`, `exhausted` alebo `non_numeric` musí producent potvrdiť rozsah a čas. Pri `connection` ide o dôkaz pre konkrétne spojenie a službu z riadka. `scope.connection_id` sa musí rovnať ID riadka. `evidence_ref` je nepriehľadný netajný odkaz na dôkaz, bez URL, tokenu, identifikácie osoby či surového výpisu. Komponent nevie overiť pravdivosť dôkazu, nevykonáva I/O. Pri nejednoznačnom profile odošlite `unknown` s `reason: "ambiguous_profile"` a bez hodnôt. Samotné prihlásenie, úspešná odpoveď ani označenie modelu nedokazujú kvótu.

Spoločnú kvótu smie adaptér výslovne označiť ako `shared` len pri doloženom `pool_id`, odkaze na dôkaz a úplnom zozname príslušných kľúčov služieb (najmenej dva). ID poolu je jedinečné v pohľade. Každý člen vrátane prijímajúceho riadka musí byť menovite doložený, aj cez rôzne služby alebo položky katalógu. Uvádzajte len členov povolených v danom pohľade. Ak nemožno bezpečne potvrdiť tento rozsah, neposielajte spoločné meranie. Komponent čísla nekopíruje na ďalšie účty ani nesčítava rovnako pomenované okná.

## Údaje a ich platnosť

* `measured` vyžaduje `quantity` (`used` alebo `remaining`), jednotku a nezáporné konečné číslo. Nula je meranie. Percento je na stupnici 0 až 100 a nenesie celkový počet. Voliteľné `total` musí byť v rovnakej jednotke a aspoň také veľké ako hodnota. Kredity neznamenajú peniaze. Medzi jednotkami neprepočítavame a neodvodzujeme druhú veličinu. Pre rôzne veličiny s inou jednotkou použite osobitné ID okna/metriky.
* `non_numeric` znamená, že je doložené, že služba neuvádza číselnú kvótu. Počet ani dostupnosť sa z toho nedajú určiť. `exhausted` znamená doložené vyčerpanie bez číselnej hodnoty. Samotný HTTP 429 na tento záver nestačí.
* `unknown`, `unavailable` a `stale` nenesú číslo. Pri chýbajúcom okne alebo zdroji použite príslušný stav. Ak služba neposkytla žiadne okná, pošlite jedno stavové okno s ID `service`. Prázdne `services` znamená prázdny zoznam. Neuvedená služba sa nedomýšľa.
* Časy sú RFC 3339 so sekundami, explicitným pásmom a najviac tromi desatinnými miestami sekundy. `measured_at` je čas merania, `valid_until` je koniec dôveryhodnosti určený producentom a `resets_at` je voliteľný koniec kvótového okna. Čísla sa skryjú pri skoršom z oboch koncov vrátane rovnosti. Čas merania v budúcnosti nie je aktuálny. Neodvodzujte koniec okna z času načítania či z obnovy predplatného.
* Pred projekciou skontrolujte jedinečnosť kľúčov služby a okien. Nejednoznačné, chybné a nekompatibilné vstupy nesmú ponechať v rozhraní skoršie platné čísla. Pri chybe načítania musí volajúci nahradiť predchádzajúcu snímku stavom nedostupnosti. Pri zmene používateľa alebo priestoru pohľad zrušte.
* V rámci v1 je tvar uzavretý. Nové hodnoty identifikátorov providerov, služieb, okien a jednotiek nevyžadujú revíziu. Nové stavy a polia treba dohodnúť v ďalšej verzii. Vstupy sú čisté JSON bez ďalších polí. Neposielajte identifikáciu osoby, históriu, účet poskytovateľa, cestu profilu, poverenia ani celé odpovede API.

## Rozdelenie práce

Chat poskytovateľa vlastní získanie, autorizáciu, dôkaz rozsahu, jednotky a obnovu dát. Spoločný modul vlastní validáciu, zobrazenie a vypršanie už prijatých meraní. Nevyžaduje pripojenie na monitor, Redimo DB ani trezor. Neprideľuje oprávnenia a nerozhoduje o odoslaní úloh agentom.
