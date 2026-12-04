# Miestny trezor poverení

Nová inštalácia pripraví vlastnú zapečatenú službu OpenBao. Pri prvom nastavení vlastník vytvorí obnovovaciu identitu na svojom počítači. Aplikácia odlíši pripravenú službu, dokončenú inicializáciu, odomknutie a úspešné prihlásenie ku konkrétnemu poskytovateľovi.

## Windows a prvý rozhovor

V prvom rozhovore rozbaľ **Trezor poverení**. Panel zobrazí stav miestneho trezoru. Výber manažérov, prihlásenie podporovaného poskytovateľa a plánovanie v sprievodcovi môžeš vykonať v spárovanom prehliadači. Prihlásenie k predplatnému dokonči v oficiálnej aplikácii poskytovateľa. Pri metóde s API kľúčom skontroluj účet, model a potvrdenie možného účtovania.

Na prvú inicializáciu alebo odomknutie trezoru potrebuješ osobný SSH prístup vlastníka k Ubuntu. Ak si prišiel cez jednorazový kód prehliadača a osobný SSH prístup ešte nemáš, priprav ho podľa [návodu na kľúče a párovanie notebooku](KLUCE.html). Otvorený rozhovor môžeš ponechať v pôvodnej karte.

Keď stav ukáže **Čaká na vlastníka**, na vlastnom notebooku otvor dvojklikom `Open-NexusVault.vbs` z celého rozbaleného inštalačného balíka. Zadaj osobný SSH účet vlastníka inštalácie a overený názov jeho servera. Sprievodca overí spojenie pred vytváraním kľúčov. Vyber súkromné miesto na pevnom lokálnom disku a potvrď cieľový server aj umiestnenie. Novú kľúčenku vytvorí v samostatnom priečinku s právami pre tvoje konto a Windows SYSTEM.

Spúšťač vyžaduje Python 3.10 alebo novší s Tcl/Tk, GnuPG s Pinentry a klienta Windows OpenSSH. Ak chýbajú, vypíše požadovanú súčasť. Zmenený alebo neznámy SSH odtlačok over zo serverovej konzoly. Pri zamietnutí prihlásenia odomkni schválený osobný SSH kľúč. Heslo obnovovacieho kľúča zadávaj iba v miestnom dialógu GnuPG.

| Stav v prvom rozhovore | Úkon vlastníka |
| --- | --- |
| Čaká na vlastníka | Vytvor nový obnovovací kľúč cez miestny spúšťač. |
| Zamknutý | Otvor miestny spúšťač a vyber existujúci súkromný priečinok obnovy. |
| Čaká na dokončenie | Vyber existujúci priečinok a dokonči prípravu úložiska. |
| Pripravený | Môžeš pokračovať v pripájaní účtov. |
| Služba nedostupná | Skontroluj na serveri služby trezoru a jeho stavovej zásuvky. |
| Stav sa nepodarilo overiť | Obnov vlastnícke spojenie s Nexusom a klikni na Obnoviť stav. |

Stav panel obnovuje aj počas práce v rozhovore. Tlačidlo ho opätovne načíta. Tlačidlo nevyvolá inicializáciu ani odomknutie. Celý osobný postup vrátane voľby priečinka je miestny. Webový prehliadač nedostáva súkromný kľúč, token ani obnovovací diel.

## Postup cez terminál na notebooku

1. Na notebooku použi Python 3, OpenSSH a GnuPG s osobným dialógom na zadanie hesla. GnuPG pre Windows je súčasťou Gpg4win. Súbor `vault-owner.py` sa spúšťa z distribúcie na notebooku. Over odtlačok SSH hostiteľa rovnakým spôsobom ako pri prvom spárovaní Nexusu. V konfigurácii SSH môžeš tomuto hostiteľovi prideliť vlastný alias.
2. Vyber nový, súkromný priečinok na šifrovanom lokálnom disku vlastníka. Na Windows ho vytvor pod vlastným používateľským profilom s prístupom iba pre vlastníka a správu zariadenia. Priečinok zdieľaný cez sieť alebo cloudovú synchronizáciu je nevhodný. Rodič vybraného priečinka musí existovať.
3. Spusť nasledujúci príkaz. Názov hostiteľa a umiestnenie priečinka nahraď svojimi hodnotami. V dialógu GnuPG zadaj silné heslo pre svoj nový obnovovací kľúč.

   ```text
   python vault-owner.py start --key-dir "CESTA_K_SUKROMNEMU_PRIECINKU" --ssh-host moj-nexus
   ```

   OpenBao vygeneruje kľúče na novom serveri. Obnovovací diel aj počiatočný správcovský token zašifruje pre tento verejný kľúč vlastníka. Notebook uloží šifrovanú obálku `nexus-envelope.json`. Úvodný profil vyžaduje jeden diel z jedného. Strata súkromného kľúča aj jeho zálohy znemožní odomknutie. Viacčlenná úschova vyžaduje samostatný návrh nositeľov dielov.
4. V GnuPG/Kleopatre vytvor chránenú zálohu súkromného kľúča s príslušnými podkľúčmi. Ulož ju spolu so šifrovanou obálkou na vlastné šifrované offline médium. Heslo ulož samostatne. Over import do osobitnej miestnej kľúčenky a dešifrovanie obálky v súkromnom prostredí vlastníka. Koordinátor potrebuje iba výsledok.
5. Po reštarte stačí akcia `unlock` s rovnakým priečinkom a hostiteľom. Správcovský token sa používa pri prvotnej konfigurácii alebo osobitnej akcii `configure`. Pripojenie poskytovateľa sa vykoná samostatne. Notebook musí zostať pod kontrolou vlastníka. Heslo pre GnuPG patrí iba do osobného dialógu.

Ak sa prenos výsledku inicializácie preruší, zopakuj `enroll` alebo `start` s rovnakým kľúčom. Server vracia pôvodnú zašifrovanú obálku. Ak OpenBao potvrdí inicializáciu bez uloženej obálky, nástroj zastaví ďalšiu prácu. V takom prípade pred vkladaním údajov vyrieš obnovu s vlastníkom.

## Rozhranie pre inštalátor a sprievodcu

- Štandardné systémové závislosti sú `acl`, `gnupg`, `sudo`, `curl`, `ca-certificates`, `util-linux`, `tar` a systemd. Po vytvorení vlastníka inštalácie a chráneného symlinku `/opt/redimo-nexus/current` spusti ako root `bash "$target/install-vault.sh"`. Skript podporuje aj `--artifacts PRIECINOK` s archívom, jeho podpisom a oficiálnym verejným kľúčom. Kontroluje vydavateľa, SHA-256 archívu aj výslednej binárky. Opakovanie inštalácie overí existujúci obsah. Modul nepodporuje automatickú výmenu verzie trezoru.
- OpenBao 2.7.3 pre x86-64 používa vlastné úložisko Raft. Dynamické systémové UID má prístup do `/var/lib/redimo-nexus-vault`. Poskytovateľom sa tento adresár nemontuje. Hostiteľ pristupuje k API cez `/run/redimo-nexus-vault/bao.sock`. TCP slučka pre Raft žije v samostatnom sieťovom priestore služby. Systemd vypína swap tejto služby a výpisy pamäte. Aj pre procesy sprostredkúvajúce tajomstvá vyžaduj ochranu swapu, žiadne výpisy pamäte a bezpečné úložisko.
- Prvý sprievodca môže z autorizovanej SSH relácie zavolať `sudo -n /usr/bin/python3 -IB /opt/redimo-nexus/current/vault-admin.py status` s prázdnym JSON objektom na štandardnom vstupe. Dostane len `initialized`, `sealed` a prípadne `cluster_id`. Rovnaká presne vymedzená sudo politika pre vlastníka povoľuje `enroll`, `unseal` a `provision`. GnuPG a súkromný kľúč ostávajú na notebooku. Sprievodca má rozlišovať chybu služieb od čakania na vlastníka. Prvý rozhovor používa výlučne vlastnícke čítanie `GET /vault/status`. Dostáva jediné pole `state`. Unix socket pre stav odpovedá obmedzenou sadou hodnôt. Nástroje vlastníka spúšťajú osobné operácie cez samostatné overené SSH spojenie. Po úspešnej konfigurácii sa do interného zoznamu OpenBao zverejní iba názov a typ KV mountu. Jeho obsah a operácie stále vyžadujú samostatné oprávnenia.
- Overiteľný identifikátor inštalácie je `cluster_id` poskytované samotným neuzamknutým OpenBao. Kopírovanie hlbokých snímok do nového zákazníckeho prostredia by prenieslo aj identitu. Obnova z rovnakého snapshotu smie predstavovať pokračovanie tej istej inštalácie.
- Natívny audit používa HMAC pre hodnoty a zapisuje do `requests.audit` pod Raft adresárom. Tento audit obsahuje prevádzkové metadáta a vyžaduje obmedzený prístup. Prevádzka má sledovať miesto, samostatne archivovať audit a po premenovaní logu poslať službe SIGHUP na jeho opätovné otvorenie. Nedostupný povinný audit môže zastaviť obsluhu požiadaviek.

## Migrácia poverení poskytovateľov

Doterajšie adaptéry držia kľúče alebo relácie v procesnej pamäti. Vybrané oficiálne aplikácie udržujú prihlásenie v súkromnom tmpfs. Súčasný proces konzoly používa rovnaké POSIX UID pre viac ako jedného manažéra. Vyžiadanie samostatného grantu sa preto povoľuje iba oddelenému servisnému UID `nxv-…` so shellom `/usr/sbin/nologin`. Konto musí vytvoriť správca konkrétnej inštalácie. Servisné UID sa nesmie recyklovať, kým existujú jeho tokeny alebo prístupové súbory.

1. V projekcii MariaDB eviduj identitu inštalácie, službu, poskytovateľa, označenie konkrétnej metódy z katalógu, stabilné UUID účtu, súhlas vlastníka, verziu KV a stav. Jedinečný kľúč má zahŕňať inštaláciu, pracovníka, poskytovateľa, metódu a UUID účtu. Referencia má tvar `bao:<cluster UUID>:<servisné meno>:<provider>:<method>:<account UUID>`. Staršie riadky s prázdnym odkazom vyžadujú osobný vstup vlastníka. ID manažéra a hlas zostávajú viazané na poskytovateľa.
2. Vlastník si vyberie konkrétny účet a metódu, potvrdí uloženie a prípadný účtovaný overovací krok. Najskôr zapíš do DB zámer s jedinečným ID akcie. Zapíš hodnotu do KV v2 cez `local_vault.store` a CAS 0. Ak má DB zápis zlyhanie s neznámym výsledkom, zopakuj overenie existujúcej referencie a verzie pred ďalším zápisom. Po potvrdení verzie ulož referenciu a skutočný výsledok spojenia. Vyžaduj výslovný CAS pri rotácii. Pôvodný platný profil zachovaj počas prechodu.
3. `grant-reader` patrí iba správcu identity pracovníka. Vytvára úzku politiku na jednu konkrétnu cestu, token najviac na 15 minút bez obnovy a súbor 0600 iba pre konkrétne UID v tmpfs. Funkcia `local_vault.read_lease(ref)` vyžaduje príslušné UID, kontroluje stav inštalácie a číta presne danú položku. Pred zmenou identity a pri odpojení zruš token podľa jeho accessora, ukonči aktívny oficiálny klient a odstráň jeho tmpfs poverenia. Osobitne rozhodni o odvolaní poverenia u poskytovateľa. Prístup na Unix socket povoľ na novom inode až po overení novej relácie. Krátkodobé granty backendu dnes nevydáva webová konzola.
4. API kľúč môže vlastník vložiť ručne pre podporovanú platenú metódu. ChatGPT, Qwen účet, Grok, Meta, Kimi a Mistral môžu vyžadovať osobné prihlásenie alebo schválenie kódu v oficiálnej aplikácii. Cloudové identity a interaktívne produkty majú vlastné pravidlá vydavateľa. Pred prenosom alebo uložením OAuth profilu over podporovaný export a obnovu v tej istej konkrétnej metóde. Pri chýbajúcej podpore po reštarte vyžiadaj osobné prihlásenie. Stav odomknutia trezoru nikdy nezakladá nový hlas, kredit alebo prevzatie úlohy.
5. Odložené pre ďalšiu integráciu ostávajú zmena schémy DB, izolované jednotky pre jednotlivé účty, prepojenie s natívnymi adaptérmi, odvolanie pri odpojení, automatizovaný manažment obnovy tokenov a overenie každej prihlasovacej metódy. Pred týmto prepojením majú adaptéry pôvodné správanie.

## Obnova rovnakej inštalácie

Na chránenom úložisku udržuj samostatne zašifrovaný natívny Raft snapshot z `bao operator raft snapshot save`, overenú integritu zálohy, kópiu zašifrovanej obálky a ochranu auditných záznamov. SQL evidenciu referencií obnov na konzistentný bod. Per-process tokeny a súbory z tmpfs sa nestrhávajú do záloh. Privátny kľúč vlastníka a jeho obnova ostávajú mimo servera.

Obnovuj cez schválenú bránu do izolovaného cieľa. Pre nový prázdny uzol OpenBao vyžaduje jednorazovú inicializáciu, odomknutie a `bao operator raft snapshot restore -force` so správcovským oprávnením do tohto cieľa. Ten krok nahradí stav cieľového uzla. Potom použi pôvodný obnovovací diel, pôvodnú koreňovú identitu alebo oficiálny postup `generate-root`. Nasaď pôvodnú zašifrovanú obálku do chráneného úložiska vlastníckeho vstupu. Verejne porovnaj len pôvodné `cluster_id`, počty a výsledky kontrol oprávnení. Odvolaj prístupové tokeny platné ku dňu zálohy skôr, než obnovený uzol dostane produkčný prístup. Znovu udeľ iba schválené krátke granty.

Primárne zdroje poskytujú postup inicializácie, inštalácie, auditu a záloh. [Inštalácia a podpisy](https://openbao.org/docs/install/) · [Inicializácia](https://openbao.org/docs/commands/operator/init/) · [Deklaratívny audit](https://openbao.org/docs/configuration/audit/) · [Raft snapshot](https://openbao.org/docs/commands/operator/raft/)

### Certifikát pre HTTPS konzolu a osobný terminál

Vlastník potrebuje svoj obnovovací priečinok a už overený osobný prístup SSH. Správca vyberie dve rôzne mená alebo meno a IPv4 toho istého Ubuntu servera. Certifikačná autorita musí do výsledného certifikátu zahrnúť obe presné hodnoty SAN a účel TLS Web Server Authentication.

Pre existujúcu konzolu na IP adrese a terminál na porte 8444 stačí jedna hodnota IP v SAN. V prvom kroku zvoľte `--service-ip IP` a v druhom použite `lan_tls_setup.py configure IP CIDR --terminal-on-own-port --cert PUBLIC_CHAIN.pem --key-ref REF`. Osobné schválenie odtlačku a čas platnosti oprávnenia sa uplatnia aj pri tejto voľbe.

1. Na notebooku spustite `python vault-owner.py tls-request --key-dir RECOVERY --ssh-host SSH_ALIAS --names NEXUS_DNS TERMINAL_DNS --csr-out server.csr`. Príkaz uloží verejnú žiadosť a vypíše odkaz začínajúci `bao:`. Server vytvorí súkromný kľúč P-256 vo svojej inštancii OpenBao. Pri obnove certifikátu rovnaký príkaz vystaví CSR pre existujúci kľúč.
2. Verejný CSR dajte podpísať svojej dôveryhodnej CA. Na server uložte verejný PEM reťazec s koncovým certifikátom ako prvým. Správca nastaví `lan_tls_setup.py configure IP CIDR --hostname NEXUS_DNS --terminal-host TERMINAL_DNS --cert PUBLIC_CHAIN.pem --key-ref REF`. Dôveru CA alebo odtlačok overuje aj pripájajúci sa klient.
3. Na notebooku nezávisle overte odtlačok schváleného koncového certifikátu cez `openssl x509 -in PUBLIC_CHAIN.pem -noout -fingerprint -sha256`. Jeho 64 hexadecimálnych znakov zadajte malými písmenami bez dvojbodiek do `python vault-owner.py tls-grant --key-dir RECOVERY --ssh-host SSH_ALIAS --fingerprint HEX`. Server overí výber oboch mien, platnosť, účel, zhodu verejného certifikátu s kľúčom a UID pred vydaním oprávnenia. Spustite alebo plánovane reštartujte službu počas nasledujúcich 15 minút a overte jej HTTPS odtlačok.
4. Po úspešnom naštartovaní zostáva kľúč v pamäti aktívneho TLS procesu. Pred ďalším štartom po vypršaní prístupu alebo po reštarte Ubuntu zopakujte osobný `tls-grant`. Po odomknutí trezoru treba použiť pôvodnú osobnú obnovovaciu súpravu. Zrušenie prístupu k položke vykoná `python vault-owner.py tls-revoke --key-dir RECOVERY --ssh-host SSH_ALIAS`. Okamžité ukončenie už bežiaceho TLS vyžaduje aj zastavenie príslušnej služby. Pri kompromitácii kľúča treba zrušiť certifikát u CA a vykonať samostatnú riadenú výmenu kľúča.

Prístup konzoly je viazaný na jedinú cestu jej TLS kľúča v konkrétnej inštancii. Osobné poverenia agentov používajú samostatné identity a oprávnenia. Inicializácia nového trezoru a zavedenie dôveryhodnej CA sú osobitné úkony vlastníka.
