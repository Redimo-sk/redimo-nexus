# Príspevok xAI do limitov Studia

Spoločný dispečer v procese prihláseného vlastníka môže po overení vlastníka zavolať `grok_limits.studio_services(cursor)`. Výsledné služby pridá k ostatným oprávneným službám v novej odpovedi `provider_limits.services` verzie 2 alebo 3. Každú odpoveď zostaví znova. Prázdny zoznam odstráni predchádzajúce služby xAI. Pri chybe databázy sa nesmie vrátiť predchádzajúca snímka. Skupiny, ostatných producentov a verejný kontrakt spravuje spoločný dispečer.

Dotaz používa iba vlastnícke pohľady nad aktívnym výberom. Identifikátor účtu ani vlákna nepreberá z prehliadača. Predplatné Grok Build a samostatné API sa neprenášajú medzi spojeniami. Otvorenie karty používa už získanú vzorku, nespúšťa prihlásenie, modelový test ani sieťový zber. Podrobnosti ACP sa pripoja len v procese vlastníka pri zhode generácie, času a platnosti vzorky. Po strate výberu, reštarte alebo vypršaní vzorky si adaptér nič nedomýšľa.

Pole `windows[].resets_at` je automatická obnova čerpania. Samotné predplatné, koniec jeho okna ani zostatok nedokazujú ručné resety alebo dátum ďalšej platby. Ak ich oprávnený zdroj nedodal, osobitné polia pre ručné resety a platbu sa vynechajú. Hodnota nula sa ponechá len pri skutočnom meraní.

## Overenie

Jednotkové testy sú v `tools/test_xai_studio_limits.py` a `tools/test_xai_billing_context.py`. V izolovanom Linuxe spustí `bash tools/test-manager-bootstrap.sh grok-acp-quota` pri nastavenom `K1_GROK_BINARY` test pripnutého klienta s miestnym testovacím poskytovateľom a súkromnou MariaDB. Nepošle prompt. Voliteľná premenná `NEXUS_XAI_STUDIO_QA` označuje súkromný výstupný súbor pre test so zapojeným dispečerom. Používa sa iba v tejto izolovanej skúške. Súbor obsahuje syntetickú odpoveď owner-overview pre kontrolu renderera.

Na VM119 držiteľ kontroluje iba už oprávnené vybrané pripojenie. Mimo inštancie sa odovzdá len typ dostupného údaja, čerstvosť a výsledok porovnania. Netreba posielať UUID spoja, účet, sumu, dátum účtovania ani snímku osobnej karty.
