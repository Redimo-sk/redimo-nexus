# Dva režimy účtu xAI Grok

Podklad pre vlastníka identity, vlastníka konzoly a Integrátora k r330. Rodič kandidáta je `e263bb7c1a6df05430087218e85778dd47432b12`. Táto vetva nemení produkčný register migrácií. Číslo 0076 patrí K7.

## Čo drží pripojenia oddelené

Predplatné používa `grok_device`, pôvodný súkromný dočasný profil Grok Build a pridelené osobné miesto. Opakované otvorenie aktívneho prihlásenia cez konzolu zachová generáciu. Stav a výsledok prihlásenia vracajú `connection_id`. Konzola má odpojenie posielať s týmto ID. Pri nezhode staré tlačidlo dostane `agent_connection_changed`. Starší klient môže v rámci toho istého režimu naďalej poslať odpojenie bez ID. Nie je to rozhranie pre bezpečný výber medzi viacerými účtami toho istého režimu.

API používa `xai_vault_api` a existujúci K9. Uloženie kľúča pridelí UUID účtu a vydá záznam súhlasu. Kým chýba výslovná väzba, účet zostane `key_saved`. Overenie ani práca nesmú prejsť na predplatné alebo staršiu priamu metódu `xai_api`. K9 v tejto vetve nepoužije osobný slot na pripojenie ani odpojenie API. Neprideľuje pracovníkov, identity, projektové členstvo ani oprávnenia k trezoru.

Vlastník identity musí existujúcim schváleným postupom zviazať ID účtu a jeho generáciu, ID príslušnej schválenej identity, ID a generáciu konkrétneho aktívneho pripojenia a ID súhlasu. Záznam `xai_k9_account_binding` tento vzťah uchová. Všetky hodnoty musia patriť k tomu istému vlastníkovi a režimu. Samotné meno účtu ani aktivácia agenta takýto vzťah nevydávajú. Broker a konzola nemajú právo zapisovať tieto väzby. K9 získava iba SELECT na pohľad s troma technickými poľami. Oprávnenie na zápis pre existujúceho vydavateľa musí potvrdiť jeho vlastník. Test využíva výlučne vydavateľa v jednorazovej databáze.

Pri výmene kľúča sa starý súhlas na novú generáciu neprenesie. Novú generáciu treba samostatne prideliť a výslovne overiť. Odstránenie API zachová technickú históriu a zastaví prácu cez K9. Zrušenie spoločného výberu v UI ostáva vlastníkom K7. Informáciu o nedostupnom účte má konzola ukázať pri pôvodnom adresátovi so zachovaným konceptom.

## Prijatie do spoločného balíka

1. Integrátor po pridelení čísla zaradí `xai-account-lifecycle.sql` ako novú rozširujúcu jednotku, nahradí `@UNIT_ID@` a prepočíta register a manifest. SQL musí ísť pred nový kód brokera. Pri aktualizácii nech jediný vykonávateľ zosúladí výmenu kódu a migráciu s existujúcou bránou. Aktívna staršia väzba K9 na osobnom slote zastaví SQL s `xai_existing_personal_api_binding`. Účet ponechať vlastníkovi, žiadne automatické odpojenie ani presun poverení.
2. Vlastníci K7 a konzoly musia v QA preukázať vydanie konkrétnej väzby pri vedomej voľbe používateľa a výber adresáta podľa ID. Na pridelenie nestačí samotné otvorenie karty. V tejto vetve nie je implementácia spoločného výberu ani produktový vydavateľ väzieb.
3. Na čistom Linux x86-64 má spoločný profil ešte pred prvým prihlásením použiť existujúci `--with-grok` a inštaláciu K9 s overeným adaptérom `xai_vault_api`. V r2 je predvolené `with_grok=0`. Voľba `Pripojiť` má byť dostupná pre skutočne pripravený režim bez prihlásenia do cudzieho účtu. Služba grok_device a worker K9 nesmú zdediť profil ani údaj o účtovaní druhého režimu.
4. Izolovanú skúšku možno zopakovať pomocou `bash tools/test-xai-account-lifecycle.sh` v jednorazovom Linuxe s MariaDB, PyMySQL a súkromným priestorom pre `/run/lock`. Premenné `B` a `QA_PYTHON` môžu označiť miestny balík MariaDB a izolovaný Python. Skript spúšťa vlastnú databázu s vypnutou sieťou a aplikuje čakajúcu jednotku dvakrát. Číslo 0000 použije len pri klasifikácii v testovacej DB. Poskytovateľ, trezor a osobné účty sa nepoužijú. Výber účtu v Chrome, odpovede poskytovateľa a suma reálnej faktúry zostávajú samostatnou spoločnou skúškou.
