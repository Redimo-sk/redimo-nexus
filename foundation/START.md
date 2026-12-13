# Začíname s REDIMO Nexus

> **Prvý štart urob v oddelenom prostredí.** Chyba Nexusu alebo agenta môže prepísať či vymazať tvoje údaje. Strata môže byť nevratná.
>
> Pre VM vytvor nový virtuálny disk. Na PC použi prázdny disk, ktorý môžeš prepísať. Ostatné disky a sieťové priečinky odpoj. Začni s vymyslenými údajmi. Pred pripojením skutočných dát over obnovu súboru zo zálohy mimo dosahu Nexusu.

Vyber, kde bude Nexus bežať. Oboma cestami ho potom budeš ovládať v prehliadači zo svojho počítača.

[Inštalovať na PC alebo notebook](START-PC.html) · [Vytvoriť VM na serveri](START-VM.html)

Odkazy na ďalšie časti návodu a Nexusu zostanú v tejto karte. Web výrobcu alebo poskytovateľa sa otvorí v novej karte. Po jeho zatvorení môžeš pokračovať tam, kde si prestal.

## Pred inštaláciou

**Vyhradený PC alebo notebook.** Ubuntu obsadí vybraný disk. Na prípravu USB použi druhý počítač. Ak chceš ponechať Windows aj svoje súbory na tom istom disku, vyber si pre Nexus iný disk alebo VM.

**Virtuálny počítač na serveri.** Ak máš prístup k serveru s Proxmox VE alebo ti na ňom správca vytvorí miesto, Nexus dostane vlastný virtuálny disk. Tvoj notebook môže ostať tak, ako ho používaš dnes.

**Ako otvoriť návod.** Pri stiahnutom ZIP-e vyber **Extrahovať všetko**, otvor rozbalený priečinok a dvojklikom otvor **START.html**. Návod si môžeš otvoriť aj na druhom počítači alebo telefóne, aby si ho videl počas reštartovania servera.

**Čo si priprav.** Potrebuješ server alebo vyhradený počítač s procesorom Intel alebo AMD, ktorý podporuje x86-64-v2 pre vektorové vyhľadávanie, napájanie, sieťový kábel alebo funkčnú spravovanú sieť, internet na stiahnutie programov a dôveryhodný ZIP Nexusu. Pre prvú malú inštaláciu môžeš vychádzať zo zostavy so 4 procesorovými jadrami, 4 GiB pamäte a 128 GiB disku. Je to východisko pre skúšku jedného uzla. Veľkosť dát, indexovanie a lokálne diktovanie ovplyvňujú potrebnú kapacitu.

[Ako otvoriť Nexus z notebooku](START-VM.html#4-otvor-nexus-na-nb-pc) · [Voliteľné prihlásenie správcu cez SSH](KLUCE.html)

**Kde skončíš.** Na Ubuntu pobežia databáza MariaDB, miestny trezor OpenBao, textové vyhľadávanie Qdrant a konzola Nexus. V prehliadači na svojom počítači si vyberieš manažérov, počet uzlov a nový projekt alebo prípravu migrácie. Na prvú skúšku stačí prázdny projekt. Prihlásenie k platenému účtu môžeš odložiť.

**Koľko to stojí?** Redimo Nexus si môžeš stiahnuť a používať bez licenčného poplatku. Server a prípadnú prevádzku v cloude si zabezpečuješ sám. Pri pripájaní manažéra uvidíš, či používa predplatné alebo API. Spotrebu API účtuje poskytovateľ podľa tvojho účtu. Aj krátke overenie modelu môže byť spoplatnené.

## Ak tým poveruješ agenta

Odovzdaj mu tento návod a zadanie: „Priprav mi jeden Ubuntu Server 24.04 LTS x86-64 podľa START.md. Najprv mi ukáž cieľ, zvolený disk, sieť a návrh prístupu. Po mojom potvrdení priprav systém, nainštaluj Nexus a spolu so mnou over prvý projekt a správu z môjho prehliadača. Zapíš iba verziu, výsledky a otvorené kroky.“

Agent si vyžiada výber VM alebo fyzického počítača, názov zariadenia, správcu, sieť a cieľové úložisko. Môže vykonať autorizované kroky cez už schválený prístup. Vlastník osobne potvrdí prípadné vymazanie konkrétneho disku, pridelí administrátorské oprávnenie, zadá svoje prihlásenie a schváli nové zariadenie. Heslá, súkromné kľúče, MFA a jednorazové odkazy patria do osobného prihlasovacieho rozhrania. Agentovi stačí výsledok kroku. Správca obnovy musí mať nezávislý prístup ku konzole VM alebo fyzickému serveru.

## 1. Priprav obraz Ubuntu na svojom NB/PC

1. Stiahni obraz s koncovkou `live-server-amd64.iso` z radu **Ubuntu Server 24.04 LTS** pre 64-bitový procesor Intel alebo AMD. Ten istý súbor môžeš použiť pre VM aj pre inštaláciu na PC/NB. [Oficiálne súbory Ubuntu 24.04](https://releases.ubuntu.com/24.04/)
2. Vo Windows rozbaľ overený ZIP Nexusu, dvakrát klikni na **Verify-UbuntuIso.vbs** a v okne zvoľ **Vybrať súbor ISO…**. Vyber stiahnutý súbor s jeho pôvodným názvom. Program skontroluje jeho obsah podľa odtlačkov z podpísaného zoznamu Ubuntu priložených k vydaniu Nexusu. Kontrola funguje offline.
3. Po výsledku **Obraz je overený** pokračuj do kapitoly **1A** pre virtuálny server alebo **1B** pre fyzický PC/NB. Ak obsah nesúhlasí, stiahni obraz znova. Ak je názov v zozname neznámy, použi nasledujúci postup.

### Ručná kontrola novšieho obrazu alebo kontrola mimo Windows

1. Vlož obraz do osobitného priečinka a z oficiálnej stránky Ubuntu k nemu stiahni `SHA256SUMS` a `SHA256SUMS.gpg`. Archív Nexus nechaj osobitne pre krok 3.
2. Over podpis zoznamu súčtov. Ak máš Ubuntu alebo Ubuntu vo WSL, otvor terminál v priečinku s tromi súbormi a spusti nasledujúci príkaz. Vo Windows s už nainštalovaným Ubuntu WSL môžeš v tomto priečinku otvoriť PowerShell a spustiť `wsl -d Ubuntu-24.04`; aktuálny priečinok over príkazom `ls`. Očakáva sa platný podpis Ubuntu CD Image s celým odtlačkom `843938DF228D22F7B3742BC0D94AA3F0EFE21092` a úspešný návrat príkazu.

   ```sh
   gpgv --status-fd 1 --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg SHA256SUMS.gpg SHA256SUMS
   ```

   Ak WSL nepoužívaš, môžeš v GnuPG pre Windows použiť `gpg --verify SHA256SUMS.gpg SHA256SUMS`. Pri chýbajúcom kľúči postupuj podľa sekcie o získaní kľúča a over **celý odtlačok** voči pokynom vydavateľa. Overenie môže urobiť aj poverený agent na dôveryhodnom stroji; pri zápise USB musí sedieť súčet tvojej konkrétnej lokálnej ISO kópie. [Overenie obrazu a podpisového kľúča](https://ubuntu.com/tutorials/how-to-verify-ubuntu)
3. V PowerShelli v tom istom priečinku porovnaj obsah ISO s podpísaným zoznamom. Príkazy vyžadujú jeden obraz a presne jeden zodpovedajúci riadok:

   ```powershell
   $images = @(Get-ChildItem -File -Filter '*live-server-amd64.iso')
   if ($images.Count -ne 1) { throw 'V tomto priečinku má byť jeden serverový ISO obraz.' }
   $image = $images[0]
   $pattern = '^([0-9a-fA-F]{64}) [ *]' + [regex]::Escape($image.Name) + '$'
   $rows = @(Select-String -LiteralPath .\SHA256SUMS -Pattern $pattern)
   if ($rows.Count -ne 1) { throw 'V zozname chýba jednoznačný súčet pre tento názov.' }
   $expected = $rows[0].Matches[0].Groups[1].Value
   if ((Get-FileHash -LiteralPath $image.FullName -Algorithm SHA256).Hash -ne $expected) {
       throw 'Obsah ISO nesúhlasí. Stiahni ho znova.'
   }
   "ISO overené: $($image.Name)"
   ```

## 1A. Virtuálny server v Proxmox VE

**Ak už máš Proxmox**, začni bodom 2. **Ak máš iba prázdny samostatný hostiteľ a chceš na ňom prevádzkovať VM**, začni bodom 1. Ak má Ubuntu používať celý PC/NB priamo, prejdi na 1B.

1. Na vyhradenom x86-64 stroji skontroluj v nastavení firmvéru zapnutú hardvérovú virtualizáciu Intel VT-x alebo AMD-V. Z oficiálnej stránky Proxmox stiahni inštalačné ISO, porovnaj SHA-256 s údajom vydavateľa a priprav samostatné štartovacie USB. Pri zápise obrazu Proxmox v Rufuse vyber režim DD, ak ho ponúkne. Spusť z USB grafický inštalátor Proxmox VE. Pred potvrdením skontroluj fyzický disk, ktorý sa prepíše. Nastav časové pásmo, heslo správcu a správny sieťový adaptér, názov hostiteľa, stabilnú správcovskú IP, bránu a DNS podľa svojej siete. Po reštarte otvor na NB/PC adresu z konzoly hostiteľa (štandardne HTTPS na porte 8006), over identitu servera a prihlás sa. Na existujúcom spoločnom hostiteľovi použije agent pridelený účet s právom vytvoriť konkrétnu VM. [Príprava hostiteľa Proxmox VE](https://www.proxmox.com/en/products/proxmox-virtual-environment/get-started)
2. Vo webovej správe vyber uzol, na ktorom má VM bežať. Skontroluj voľnú RAM, disk a privátnu sieť. Vyber úložisko podporujúce **ISO Images → Upload** a nahraj overené **Ubuntu Server** ISO. Na disk VM vyber úložisko podporujúce obrazy diskov; môže byť iné než úložisko ISO.
3. Klikni **Create VM**. Na karte **General** zadaj voľné VM ID a názov, napríklad `nexus-pilot`. Na **OS** vyber nahraté Ubuntu ISO a typ Linux. Na **System** pre prvú skúšku ponechaj kompatibilné predvolené hodnoty. Na **Disks** vytvor nový virtuálny disk. Na **CPU → Type** vyber **x86-64-v2-AES**, ak ho hostiteľ podporuje. Pri už vytvorenej VM zmeníš typ po jej vypnutí cez **Hardvér → Procesory**. Potom ju znova spusti. Inštalátor si schopnosti procesora v Ubuntu overí pred zmenami. Ako úvodné dimenzovanie pilotnej konzoly použi **128 GiB disku, 4 virtuálne CPU a 4096 MiB RAM**; import dát a indexovanie budú vyžadovať vlastné meranie. Na **Network** vyber bridge vedúci do schválenej siete a prípadný VLAN tag podľa správcu.
4. Na **Confirm** over, že VM má iba nový virtuálny disk. Zdieľané priečinky a priame pripojenie fyzického disku sprístupňujú údaje z hostiteľa. Pre prvú skúšku ich nechaj odpojené. Porovnaj uzol, VM ID, úložisko, veľkosť a sieť s dohodnutým cieľom. Dokonči vytvorenie. Vyber VM → **Start** → **Console**. Prvým výsledkom má byť inštalátor Ubuntu. Ak sa neotvorí, skontroluj pripojené ISO a **Options → Boot Order**. Pokračuj krokom 2 nižšie. Agent zaznamená VM ID a umiestnenie disku pre prípad obnovy.

**Máš už pripravenú šablónu Ubuntu Cloud-Init?** Pri vytváraní bežnej VM z ISO môžeš tento odsek preskočiť. Pri novom klone najprv v Proxmoxe vyber svoju VM a otvor **Hardware**. Ak v zozname chýba disk CloudInit, pridaj ho cez **Add → CloudInit Drive**. Pred prvým štartom klonu otvor **Cloud-Init**. Do poľa **User** zadaj meno svojho účtu Ubuntu a do **SSH public key** vlož verejný riadok z postupu [Kľúče a párovanie](KLUCE.html). Pri sieťovom adaptéri môžeš ponechať DHCP. Použi **Regenerate Image**, spusť klon a over adresu aj odtlačok servera z jeho dôveryhodnej konzoly. Ak má účet v cloudovom obraze iba kľúč alebo zamknuté heslo, po otvorení Nexusu zvoľ **Použiť kód alebo spárovanie cez správcu** a pokračuj podľa [postupu pre jednorazový kód](#prihlasenie-jednorazovym-kodom). Ak začínaš bez kľúča a chceš si zvoliť heslo v inštalátore Ubuntu, použi vyššie uvedený postup s ISO. [Nastavenia Cloud-Init v Proxmox VE](https://github.com/proxmox/pve-docs/blob/master/qm-cloud-init.adoc)

**Voliteľné pre správcu už bežiacej Proxmox VM:** Ak chce vlastník zvoliť heslo pre svoj existujúci účet Ubuntu a vo VM je povolený a funkčný **QEMU Guest Agent**, otvor na správnom uzle Proxmoxu **Shell**. Skontroluj ID VM a meno účtu určeného pri inštalácii Nexusu. Spusti `qm guest passwd ID MENO` s týmito dvoma údajmi. Nové heslo zadaj osobne dvakrát do skrytých výziev terminálu. Potom použi meno a nové heslo v overenom prehliadači podľa [prvého vstupu cez súkromnú LAN](#prvy-vstup-cez-sukromnu-lan). Ak už účet má použiteľné heslo, tento krok preskoč. [Príručka príkazu qm](https://pve.proxmox.com/pve-docs/qm.1.html)

## 1B. Ubuntu priamo na fyzickom PC/NB

1. Priprav napájanie, sieť (najjednoduchšie Ethernet), prístup ku klávesnici a obrazovke a prázdny USB kľúč s väčšou kapacitou než ISO. Na PC/NB potvrď model a kapacitu interného disku. Ak na ňom majú zostať existujúce dáta alebo systém, použi samostatný prázdny disk alebo zvoľ VM. Zálohu potrebných dát over ešte pred štartom inštalácie.
2. **Na pracovnom Windows NB/PC** spusti Rufus z oficiálneho zdroja. V **Device** vyber podľa názvu a kapacity správny USB kľúč. Cez **SELECT** vyber overené Ubuntu Server ISO. Pre bežný novší stroj s UEFI použi kompatibilnú kombináciu GPT/UEFI. Stlač **START**, pri ponuke spôsobu zápisu Ubuntu vyber odporúčaný ISO režim a potvrď prepísanie presne tohto USB kľúča. Po stave **READY** ho bezpečne vysuň. [Rufus](https://rufus.ie/) · [Postup Ubuntu pre Windows](https://ubuntu.com/tutorials/create-a-usb-stick-on-windows)
3. **Na cieľovom PC/NB** vlož USB a otvor jednorazovú ponuku štartu (často F12, Esc alebo kláves uvedený výrobcom). Skontroluj, že záložné a externé dátové disky sú odpojené. Vyber USB v režime UEFI a potom inštaláciu Ubuntu Server. Ak USB v ponuke chýba, over dokončenie zápisu a režim zavedenia. Pokračuj krokom 2. Pri notebooku ešte pred trvalou prevádzkou otestuj správanie po zatvorení veka a návrate napájania.

## 2. Dokonči Ubuntu a priprav prístup zo svojho NB/PC

1. V konzole VM alebo na obrazovke fyzického počítača vyber jazyk, klávesnicu a **Ubuntu Server**. V sieti skontroluj adresu z DHCP alebo nastav údaje pridelené správcom. Pokračuj až s funkčnou cestou do vlastnej siete a prístupom k repozitárom Ubuntu. Proxy vypĺňaj, ak ho sieť vyžaduje. Aby sa po reštarte nezmenila adresa Nexusu, v správe smerovača otvor zoznam prenájmov DHCP, vyber tento server podľa MAC adresy jeho sieťovej karty a rezervuj preň pridelenú IP. Ak sieť spravuje iná osoba, vyžiadaj si rezerváciu alebo dohodnutú voľnú statickú adresu mimo dynamického rozsahu vrátane prefixu, brány a DNS. Adresu napevno nastav až po tomto overení. Z notebooku potom over spojenie pred inštaláciou aj po reštarte.
2. Obrazovka úložiska rozhoduje o tom, ktoré údaje inštalátor Ubuntu prepíše. Ak disk nevieš jednoznačne určiť, vráť sa späť a skontroluj ho. Pri prázdnej VM vyber jej nový virtuálny disk. Pri fyzickom PC/NB porovnaj model a kapacitu interného disku. Voľbu **Use an entire disk** potvrď iba pre disk, ktorý vlastník výslovne určil na prepísanie. V súhrne ešte raz skontroluj cieľ. [Sprievodca inštaláciou Ubuntu Server](https://documentation.ubuntu.com/server/tutorial/basic-installation/)
3. Na obrazovke **Profile configuration** zvoľ názov servera, svoje používateľské meno a heslo. Tento prvý bežný účet Ubuntu bude vlastníkom Nexusu. Zapamätaj si presné **používateľské meno** a heslo. Voľbu **Install OpenSSH server** vyber, ak chceš aj vzdialenú správu alebo prenos súborov cez SSH. Na otvorenie Nexusu cez súkromnú LAN stačí osobná konzola Ubuntu a prehliadač na notebooku.
4. Odpoj inštalačné médium na výzvu a reštartuj. Na fyzickom PC/NB použi jeho obrazovku a klávesnicu. Pri VM otvor v Proxmoxe **konkrétnu VM → Console**. Po výzve `login:` napíš svoje meno používateľa Ubuntu a potom heslo. Pri písaní hesla sa znaky nezobrazujú. Príkazy `whoami`, `cat /etc/os-release`, `uname -m` a `hostname -I` majú ukázať tvoj bežný účet, Ubuntu 24.04, x86_64 a adresu Ubuntu v dohodnutej sieti. Účet správcu Proxmoxu slúži na otvorenie obrazovky VM. Na zobrazenie párovacieho kódu budeš potrebovať prihlásenie priamo do Ubuntu pod účtom, ktorý vykoná inštaláciu Nexusu.

Ak budeš inštalovať z Windows cez svoj účet Ubuntu a heslo, na obrazovke **SSH Setup** vyber **Install OpenSSH server** a skontroluj voľbu **Allow password authentication over SSH**. Pri importe vlastného verejného kľúča môže Ubuntu prihlasovanie heslom predvolene vypnúť. V sieti, ktorú spravuje niekto iný, použi spôsob prístupu pridelený správcom. [Obrazovka SSH v inštalátore Ubuntu](https://canonical-subiquity.readthedocs-hosted.com/en/latest/tutorial/screen-by-screen.html#ssh)

**Pokračuješ cez súkromnú LAN?** Prejdi priamo na [3. Nainštaluj Nexus](#3-nainstaluj-nexus). Nasledujúce dve časti sa používajú pri voliteľnej správe cez SSH.

## Vytvor si vlastný kľúč pre voliteľné SSH

Pre prvé párovanie cez prehliadač otvor postup pre [serverovú VM](START-VM.html#4-otvor-nexus-na-nb-pc) alebo [Ubuntu na PC/NB](START-PC.html#4-otvor-nexus-na-nb-pc).

Tento postup je spoločný pre Ubuntu na PC/NB aj pre Ubuntu vo VM. **SSH kľúč notebooku** je tvoj prístup ku konkrétnemu serveru. Má súkromnú časť, ktorou trezor podpíše prihlásenie, a verejnú časť, ktorú pridáš do Ubuntu. **Odtlačok servera** overuje opačný smer: podľa neho spoznáš, že sa pripájaš k správnemu Ubuntu. **Obnovovací kľúč trezoru Nexus** si vytvoríš osobitne po prvom vstupe. Tieto tri údaje si pomenuj podľa účelu.

### Ak máš osobný počítač a vytváraš prvý SSH kľúč

1. Na notebooku si priprav správcu kľúčov s funkciou podpisovania cez SSH. Ak už používaš takýto trezor, vytvor v ňom samostatnú položku pre tento Nexus. Nasledujúci príklad používa aplikáciu 1Password Desktop. Ak ju používaš prvý raz, stiahni aplikáciu od výrobcu, prihlás sa do svojho účtu a otvor svoj súkromný trezor. [Oficiálny postup pre 1Password](https://www.1password.dev/ssh/get-started)
2. Pridaj novú položku typu **SSH Key** a nazvi ju napríklad **Nexus – môj notebook**. V ponuke súkromného kľúča zvoľ generovanie nového kľúča, vyber **Ed25519**, potvrď vytvorenie a položku ulož. Na jej karte uvidíš verejný kľúč a krátky odtlačok **SHA256**. Heslo trezoru a súkromná časť zostávajú v správe vlastníka.
3. V nastaveniach aplikácie pod **Developer** povoľ SSH agent. Podpisovanie potom schvaľuješ v okne trezoru. Windows umožňuje systémový podpisovací vstup používať jednej službe naraz. Ak ho už používa iný trezor alebo firemný nástroj, pokračuj postupom pre spravovaný notebook. Na osobnom počítači nájdeš v návode výrobcu aj postup pre kontrolu služby Windows. [Nastavenie vo Windows](https://www.1password.dev/ssh/get-started)
4. V položke vyber **Public Key** a skopíruj jeden celý riadok začínajúci napríklad `ssh-ed25519`. Nasledujúca kapitola ukazuje, kam ho v Ubuntu pridať. Môžeš uložiť aj verejnú kópiu s príponou `.pub`. Vlastník osobne potvrdzuje výzvu na podpis pri prvom spojení.
5. Na konzole Ubuntu si odčítaj odtlačok **servera**. Na notebooku ho pri prvom spojení porovnaj znak po znaku. Rovnaký názov alebo adresu potom používaj v celom postupe. Po registrácii kľúča vykonáš skúšku prihlásenia príkazom `whoami` podľa nasledujúcej kapitoly. Ak si v správcovi kľúčov podpis zamietol alebo sa zmenil odtlačok, obnov spojenie až po zistení príčiny.

### Ak máš pracovný notebook s centrálnym trezorom

Požiadaj správcu tímového trezoru o nový SSH kľúč pre **tento notebook a konkrétny účet vlastníka na serveri Nexus**. Potrebuješ oprávnenie podpisovať cez SSH agenta na notebooku. Vyžiadaj si verejný súbor `.pub`, jeho odtlačok SHA256, postup odvolania a pri vlastnom agentovi aj adresu a nastavenie pre Windows OpenSSH. Súkromný kľúč zostáva v trezore. Vydanie kľúča, pridanie jeho verejnej časti do Ubuntu a prvé prihlásenie môžeš overiť postupne. Keď Ubuntu prijme verejný kľúč, ale Windows hlási „Error connecting to agent“, správca má na notebooku sprevádzkovať podpisovanie tým istým kľúčom. Stačí mu oznámiť verejný odtlačok a znenie chyby. Po oprave vyskúšaj podpis a potom prihlásenie podľa návodu nižšie.

Na notebooku otvor PowerShell. Pri vlastnom podpisovacom agentovi nastav v tomto okne `$env:SSH_AUTH_SOCK = Read-Host 'Adresa agenta od správcu'` a zadaj konkrétnu adresu jeho Windows named pipe. Pri štandardnom Windows agentovi so správne nastaveným prostredím tento krok preskoč. Potom zadaj cestu k dodanému verejnému súboru.

```powershell
$pubKeyPath = Read-Host 'Úplná cesta k súboru .pub'
ssh-keygen.exe -lf "$pubKeyPath" -E sha256
if ($LASTEXITCODE -ne 0) { throw 'Skontroluj cestu a formát verejného kľúča.' }
```

Porovnaj celý vypísaný odtlačok s **odtlačkom osobného kľúča** od správcu. Ak správca obmedzil kľúč na konkrétny účet a server, preskoč nasledujúci príkaz. Taký kľúč sa overuje skutočným prihlásením v časti **Spáruj notebook so svojím Ubuntu**. Pri ostatných kľúčoch môžeš po zhode odtlačku spustiť skúšku podpisu. Ak trezor zobrazí výzvu, over názov kľúča a potvrď túto konkrétnu skúšku osobne.

```powershell
ssh-add.exe -T "$pubKeyPath"
if ($LASTEXITCODE -ne 0) { throw 'Podpis sa nepotvrdil. Over podpisovacie právo, odomknutie a adresu agenta.' }
```

Úspech s návratovým kódom 0 potvrdzuje podpis týmto kľúčom. Prístup na server overíš v časti **Spáruj notebook so svojím Ubuntu**. `ssh-add` vyberá agenta cez `SSH_AUTH_SOCK` alebo systémový predvolený vstup. Pri prihlásení môže `ssh.exe` použiť pre konkrétny SSH alias vlastné nastavenie `IdentityAgent`, ktoré má prednosť. Zosúlaď ho s otestovaným agentom podľa návodu správcu. Účinné nastavenie pre príkladový alias skontroluješ cez `ssh.exe -G nexus | Select-String '^identityagent '`. Premenná nastavená v PowerShelli platí v tomto okne a procesoch, ktoré z neho spustíš. Pre bežný dvojklik použi správcom nastavený alias alebo systémového agenta. [Skúška podpisu v OpenSSH](https://man.openbsd.org/ssh-add) · [Nastavenie IdentityAgent](https://man.openbsd.org/ssh_config#IdentityAgent)

### Keď notebook stratíš alebo vymeníš

V správe trezoru odvolaj podpisovacie právo strateného zariadenia. Z dôveryhodnej konzoly servera odstráň z účtu vlastníka iba riadok so zodpovedajúcim verejným odtlačkom. Pre nový notebook vytvor nový kľúč a zopakuj skúšku. Pri plánovanej výmene najprv úspešne over nový prístup, potom ukonči staré relácie a odober starý kľúč. Prístup ku konzole servera si ponechaj po celý čas.

### Obnovovací kľúč po prvom otvorení Nexusu

Na vlastnom Windows otvor **Open-NexusVault.vbs**, keď panel **Trezor poverení** zobrazí **Čaká na vlastníka**. Sprievodca potrebuje Python s Tcl/Tk, GnuPG a OpenSSH. Zadaj overenú SSH adresu, vyber nový súkromný priečinok a v miestnom okne GnuPG zadaj heslo k novému kľúču. Vznikne chránená kľúčenka vlastníka a zašifrovaná obnovovacia obálka. Pred vložením prvého tajomstva odlož zálohu kľúča aj obálky na vlastné šifrované médium a vyskúšaj obnovu podľa [návodu k trezoru](VAULT.md). Stav **Pripravený** a úspešná skúška obnovy sú dve samostatné kontroly.

## Spáruj notebook so svojím Ubuntu cez SSH

1. Ak verejný kľúč vlastníka nebol pridaný pri inštalácii, v konzole servera **pod osobným účtom vlastníka** spusti `mkdir -p -m 700 ~/.ssh`, potom `nano ~/.ssh/authorized_keys`. Pridaj celý verejný riadok zo súboru s príponou `.pub`, zachovaj pôvodné riadky, ulož cez Ctrl+O, Enter a ukonči Ctrl+X. Ak editor nano chýba, použi `sudo apt-get install nano`. Nastav `chmod 700 ~/.ssh` a `chmod 600 ~/.ssh/authorized_keys`.
2. Na NB/PC otvor terminál a skontroluj `ssh -V`. Ak Windows príkaz nepozná, v Nastaveniach vyhľadaj Voliteľné súčasti a pridaj **OpenSSH Client**. Otvor nové okno PowerShellu. Ak názov servera ešte nie je dostupný cez DNS, použi jeho IP. Spusti `ssh -o HostKeyAlgorithms=ssh-ed25519 jana@nexus` s vlastným účtom a adresou. Pri prvom spojení porovnaj odtlačok s údajom priamo z konzoly. Over `whoami` a `hostname`, potom `exit`. Pri prístupe cez SSH alias používaj ten istý alias aj pri kopírovaní a spúšťači. Pred prvým spustením SSH variantu zadaj na Windows v PowerShelli `ssh -o BatchMode=yes -o PreferredAuthentications=publickey -o StrictHostKeyChecking=yes jana@nexus whoami`. Musí sa vypísať tvoje meno bez výzvy na heslo servera. Pri chybe najprv odomkni SSH kľúč v osobnom správcovi a skontroluj používateľské meno, verejný kľúč aj adresu. Agent má vlastný autorizovaný prístup. [OpenSSH v Ubuntu](https://ubuntu.com/server/docs/how-to/security/openssh-server/)

## 3. Nainštaluj Nexus

### Spusti inštaláciu z Windows

Na notebooku otvor **Prieskumník** (Windows + E), nájdi overený ZIP vydania a zvoľ **Extrahovať všetko**. V rozbalenom priečinku dvakrát klikni na **Install-Nexus.vbs**. Pôvodný ZIP si ponechaj spolu s jeho SHA-256 získaným dôveryhodnou cestou. Ak máš otvorený online návod, rozbalený priečinok nájdeš na notebooku podľa miesta, ktoré si vybral pri extrakcii. V lokálnom návode môžeš tlačidlom **Zobraziť rozbalený priečinok vydania** otvoriť jeho obsah na novej karte. Ak prehliadač otvorenie obmedzí alebo ukáže len zoznam súborov, použi Prieskumník a dvojklik na **Install-Nexus.vbs**.

- **Inštaluješ vlastný server.** Zvoľ osobnú inštaláciu. Vyber ZIP, vlož odtlačok vydania, súkromnú adresu servera a meno používateľa, ktoré si zvolil pri inštalácii Ubuntu. Počítač potrebuje službu SSH s povoleným prihlásením tvojím heslom a tvoj účet musí môcť použiť sudo. Pri prvom spojení vlož verejný **odtlačok SSH** z dôveryhodnej konzoly správneho Ubuntu. Na už overenom serveri môžeš toto pole ponechať prázdne. Stlač **Nainštalovať**.
- Windows zobrazí prihlásenie k tvojmu účtu Ubuntu. Pred zadaním hesla skontroluj meno, adresu a port. Prvé spojenie overí procesor a prenesie balík. Druhé vykoná inštaláciu. Ak Ubuntu požiada o oprávnenie správcu, zobrazí sa ďalšie systémové okno s názvom úkonu. Po potvrdení počkaj na otvorenie prehliadača. Ak sa počas inštalácie preruší spojenie, najprv skús **Otvoriť existujúci Nexus** a skontroluj stav servera.
- **Inštaluje poverený správca alebo agent.** Vypni osobnú inštaláciu, zadaj prihlasovacie meno svojho správcu a osobitne meno vlastníka Nexusu. Správca použije vlastný schválený SSH kľúč a už pridelené oprávnenie na inštaláciu cez root alebo sudo bez výzvy. Odovzdanie karty vlastníkovi nájdeš v kroku 4.
- **Začínaš s prázdnou VM alebo PC/NB.** Najprv dokonči kroky 1 a 2 vrátane inštalácie Ubuntu. Ak nemáš pripravený správcovský SSH prístup, môžeš použiť miestnu konzolu Ubuntu a osobne potvrdiť `sudo` podľa postupu nižšie.
- **Po inštalácii** sa na notebooku otvorí predvolený prehliadač Windows alebo osobitne zvolený Chrome. Na čerstvom Nexuse zadaj meno a heslo svojho účtu Ubuntu a klikni na **Prihlásiť sa**. Ak má účet iba kľúč, nájdeš v kroku 4 aj postup párovania. Súhlas s rizikom a prihlásenie svojho účtu ChatGPT potvrdzuješ osobne.

### Kde v Ubuntu nájdem meno, adresu a odtlačok

Otvor obrazovku **už nainštalovaného Ubuntu**. Pri VM je to jej vlastná konzola v Proxmoxe, pri PC alebo notebooku jeho obrazovka. Prihlás sa osobným menom, ktoré si vytvoril v Ubuntu. Nasledujúce tri príkazy zadaj po jednom. Sú dostupné aj pred skopírovaním Nexusu na server.

```sh
whoami
hostname -I
ssh-keygen -l -E sha256 -f /etc/ssh/ssh_host_ed25519_key.pub
```

Prvý riadok ti dá používateľské meno. Z druhého vyber adresu Ubuntu v rovnakej súkromnej sieti ako notebook. V poslednom výpise odčítaj iba celý údaj začínajúci `SHA256:` a končiaci pred medzerou. To je verejný odtlačok **servera SSH** pre inštalačné okno. Odtlačok ZIP-u nájdeš osobitne pri vydaní. Ak Ubuntu verejný súbor nenájde alebo zobrazuje viac neznámych sietí, pokračuj miestnym spôsobom v nasledujúcej časti. Pri predvolenom osobnom režime má byť v Ubuntu nainštalovaný OpenSSH server a povolené prihlásenie heslom. Pri importe vlastného SSH kľúča môže inštalátor Ubuntu prihlásenie heslom vypnúť. [Obrazovky inštalácie Ubuntu Server](https://canonical-subiquity.readthedocs-hosted.com/en/latest/tutorial/screen-by-screen.html#ssh)

### Inštalácia priamo v konzole Ubuntu

**Prvá inštalácia bez SSH kľúča.** Prihlás sa osobným menom z inštalácie Ubuntu na obrazovke PC/NB alebo v konzole konkrétnej VM. Potrebuješ bežné oprávnenie svojho účtu použiť sudo s vlastným heslom. SSH kľúč aj vzdialeného správcu môžeš riešiť neskôr. Na Windows po tejto miestnej inštalácii použiješ spúšťač na otvorenie už bežiaceho Nexusu.

Na notebooku nechaj rozbalenú kópiu vydania so spúšťačom **Open-Nexus.vbs**. Ten istý overený ZIP ulož na Ubuntu do domovského priečinka vlastníka pod názvom `nexus-foundation.zip`. Vyber si dostupný spôsob prenosu.

- Pri distribúcii cez HTTPS môžeš súbor stiahnuť na Ubuntu z dôveryhodnej adresy konkrétneho vydania. V konzole spusti `read -r -p 'HTTPS adresa ZIP-u vydania: ' release_url`, vlož distribučnú adresu a potom spusti `curl --fail --location --proto '=https' --proto-redir '=https' --output ~/nexus-foundation.zip "$release_url"`. Pomocou `sha256sum ~/nexus-foundation.zip` porovnaj celý odtlačok s hodnotou, ktorú vydavateľ oznámil dôveryhodnou cestou.
- Pre prenos bez SSH ulož ZIP na USB pod názvom `nexus-foundation.zip`. V Ubuntu pomocou `lsblk -o NAME,SIZE,LABEL,FSTYPE,MOUNTPOINTS` nájdi vložené médium podľa názvu a kapacity. Na VM môže správca rovnaký súbor pripojiť ako virtuálne médium. Ak je médium pripojené, skopíruj ZIP z jeho uvedeného priečinka. Ak ešte pripojené nie je, nasledujúce príkazy spusti **po jednom**. Na výzvu zadaj cestu oddielu daného média, napríklad `/dev/sdb1`, alebo zariadenie vloženého virtuálneho CD, napríklad `/dev/sr0`. Pri chybe ďalej nepokračuj.

  ```sh
  read -r -p 'Oddiel USB alebo virtuálne CD: ' medium
  ciel=$(mktemp -d)
  sudo mount -o ro,nosuid,nodev,noexec -- "$medium" "$ciel"
  cp -- "$ciel/nexus-foundation.zip" ~/nexus-foundation.zip
  sudo umount -- "$ciel"
  rmdir -- "$ciel"
  sha256sum ~/nexus-foundation.zip
  ```

  Pred rozbalením porovnaj všetkých 64 znakov SHA-256 s údajom vydavateľa získaným dôveryhodnou cestou. ZIP aj návod môžeš preniesť bez internetu. Prvý štart čistého Ubuntu si počas inštalácie sťahuje systémové balíky a programy.
- Ak už máš schválený prístup SSH, na notebooku v priečinku s archívom použi `scp nexus-foundation.zip jana@nexus:~/`. Nahraď meno a adresu svojimi údajmi.

Teraz už píšeš do konzoly Ubuntu na serveri. Zadaj nasledujúce príkazy. Pri `sudo` zadávaš heslo svojho účtu Ubuntu. Počas písania hesla obrazovka nezobrazuje znaky.

```sh
python3 -m zipfile -e ~/nexus-foundation.zip ~/nexus-prvy-start
cd ~/nexus-prvy-start
bash setup-ubuntu.sh --check
bash instalovat.sh
```

Ak potrebuješ údaje pre voliteľné SSH vo Windows, z rozbaleného vydania spusti `bash instalovat.sh --identita-servera`. Na osobnej obrazovke uvidíš názov servera, svoje prihlasovacie meno a pri jednoznačne určenej sieti súkromnú IPv4. Ak SSH beží s predvoleným kľúčom ED25519 na porte 22, uvidíš aj jeho verejný odtlačok `SHA256:…`. Porovnaj ho s odtlačkom rovnakého typu na notebooku. Odtlačok SSH slúži na overenie servera pri správe cez SSH. Pre spúšťač prehliadača použi samostatný celý údaj začínajúci `https://`.

Pomocník `bash instalovat.sh` sa spúšťa pod tvojím bežným menom na miestnej konzole. Vyžiada si osobné potvrdenie pre `sudo bash setup-ubuntu.sh`. Po dokončení sa vráti k tvojmu účtu a zobrazí verejné údaje servera. Na notebooku otvor **Open-Nexus.vbs**, použi potvrdenú HTTPS adresu z Ubuntu a na overenej stránke sa prihlás osobným menom a heslom účtu vlastníka Ubuntu. Ak účet používa iba kľúč, vyžiadaj si na osobnej konzole Ubuntu kód príkazom `nexus-pripojit` a v prehliadači zvoľ **Použiť kód alebo spárovanie cez správcu**. Potom v prehliadači osobne rozhodni o upozornení na riziko a pokračuj sprievodcom. Pri priamom spustení `sudo bash setup-ubuntu.sh` sa po inštalácii odhlás a znova osobne prihlás do Ubuntu.

Inštalátor vytvorí vyhradený servisný účet, priradí vlastníctvo tvojmu osobnému účtu a spustí databázu aj služby. Na čistej inštalácii predvolene pripraví **HTTPS v súkromnej LAN**. Na dôveryhodnej konzole Ubuntu si odčítaj celý spojovací údaj v tvare `https://IP:8443/#sha256=…`. Použi skutočný výpis vrátane všetkých 64 znakov odtlačku. NB/PC musí mať spojenie so schválenou privátnou sieťou servera. Ak sa zobrazí viac možných sieťových rozhraní alebo inštalátor nevypíše potvrdenú adresu, skontroluj správnu privátnu adresu VM alebo PC so správcom.

Ak vyžaduješ prevádzku iba cez lokálne rozhranie a vlastný SSH tunel, pri tejto inštalácii zvoľ **`sudo bash setup-ubuntu.sh --local-only`**. Pre túto voľbu použi nižšie uvedený postup SSH. Pri oboch možnostiach ostáva MariaDB na lokálnom sockete Ubuntu.

### Pred vstupom z notebooku

Na Ubuntu zadaj `systemctl is-active mariadb redimo-nexus redimo-nexus-vault redimo-nexus-vector redimo-nexus-vector-gateway`. Očakávaj päť riadkov `active`. Ak niektorý chýba, poznač si názov služby a jej stav. Pri výpadku internetu môžeš po obnovení siete zopakovať pôvodný inštalačný príkaz z toho istého ZIP-u pod tým istým vlastníkom. Pri hlásení o inom vydaní alebo existujúcich údajoch sa vráť k overeniu cieľa a postupu zmeny.

Trezor začína zapečatený. Po odsúhlasení vstupu rozbaľ v prvom rozhovore **Trezor poverení**. Keď vidíš **Čaká na vlastníka**, vo Windows otvor z rozbaleného priečinka **Open-NexusVault.vbs**. Tento samostatný sprievodca trezorom na notebooku používa osobné SSH spojenie, GnuPG a Python podľa návodu k trezoru. Môžeš ho pripraviť po vstupe do konzoly. Vlastník si u seba vytvorí obnovovací kľúč a jeho chránenú zálohu. Tieto kroky urob pred ukladaním prvých tajomstiev. Postup vrátane odomknutia po reštarte je v [návode k miestnemu trezoru](VAULT.md). Počiatočný vektorový index je prázdny.

Pri automatizovanej inštalácii môže poverený agent použiť vlastné schválené správcovské spojenie cez SSH alebo konzolu hypervízora. Na čistom Ubuntu spustí `bash setup-ubuntu.sh --owner MENO` ako root, prípadne `sudo -n bash setup-ubuntu.sh --owner MENO` cez už poverený správcovský účet. MENO je osobný existujúci účet vlastníka. Opakovanie inštalácie overuje pôvodného vlastníka. Webová služba používa vlastný systémový účet. Osobné heslo Ubuntu zadáva vlastník priamo na overenej prihlasovacej obrazovke. Agentovi heslo neposielaj.

### Inštalácia zo správcovského notebooku cez SSH

Ak správca alebo poverený agent už má vlastný administrátorský SSH prístup do čistého Ubuntu 24.04, môže z notebooku nainštalovať Nexus na server pre určeného používateľa. Priprav skutočný osobný účet vlastníka v Ubuntu, dôveryhodný ZIP vydania a jeho SHA-256 získaný nezávisle od ZIP-u. Otvor PowerShell v rozbalenom vydaní na Windows. Použi vlastný účet správcu a známu privátnu IPv4 alebo už overený SSH alias s privátnou IPv4 v nastavení `HostName`. Použi už overený záznam servera v OpenSSH alebo pridaj do príkazu parameter `-HostFingerprint` s celým odtlačkom z konzoly Ubuntu. Pri aliasoch platia aj nastavenia portu, konkrétnej identity a SSH agenta.

```powershell
$release = Read-Host 'Cesta k overenému ZIP-u tohto vydania'
$sha = Read-Host 'Očakávaný SHA-256 od vydavateľa'
.\Install-NexusSsh.ps1 -Server nexus-lan -Admin spravca -Owner jana -Archive $release -Sha256 $sha -CheckOnly
.\Install-NexusSsh.ps1 -Server nexus-lan -Admin spravca -Owner jana -Archive $release -Sha256 $sha
```

Nahraď `nexus-lan`, `spravca` a `jana` vlastnými údajmi. Prvý príkaz so spúšťačom skontroluje balík, potvrdený SSH server a vopred delegované oprávnenie root alebo `sudo -n`. Druhý prenesie overený balík do jednorazového priečinka, znova skontroluje jeho odtlačok a všetky súbory a spustí štandardný `setup-ubuntu.sh --owner`. Po kontrole živej služby vypíše verejný spojovací údaj a odovzdá ho spúšťaču prehliadača. Pri vlastnom dôveryhodnom certifikáte otvorí potvrdenú HTTPS adresu. Pre automatizovanú prípravu bez otvorenia prehliadača uveď `-NoBrowser`. Samostatnú schválenú konfiguráciu OpenSSH možno zvoliť cez `-SshConfig`.

Ak SSH odmietne identitu, hostiteľ sa zmenil alebo `sudo -n` chýba, správca najprv preverí vlastné existujúce oprávnenia. Pri prvom otvorení môže poverený správca spárovať prehliadač postupom v nasledujúcej časti. Osobný súhlas s rizikom a prihlásenie poskytovateľov vykoná vlastník v prehliadači.

## 4. Otvor Nexus na NB/PC

Nová konzola najprv zobrazí **Pred vstupom do Nexusu** s odporúčaním izolácie a overenia zálohy. Po prečítaní zvoľ **Pokračovať k prihláseniu** alebo **Odísť**. Až po overení osobného účtu môže vlastník tlačidlom **Odsúhlasiť riziko** uložiť rozhodnutie pre zobrazené podmienky a otvoriť sprievodcu. Ak už vlastník tieto podmienky prijal, pokračuje rovno do svojho pracovného priestoru.

### Prvý vstup cez súkromnú LAN

1. **Inštaloval si z notebooku cez Install-Nexus.vbs?** Prehliadač sa otvorí automaticky. Pokračuj druhým krokom. Ak si inštaloval priamo na serveri, na notebooku s Windows dvakrát klikni na **Open-Nexus.vbs** v rozbalenom vydaní. Spusti ho bez parametrov. Otvorí predvolený prehliadač Windows alebo osobitne zvolený Chrome. Ak spúšťač ešte nepozná server, zobrazí odporúčanie izolácie. Kliknutím na **Pokračovať** otvoríš pole na verejný spojovací údaj. Vlož doň celý údaj `https://IP:8443/#sha256=…` z konzoly Ubuntu a potvrď. Tento údaj je verejná adresa a odtlačok certifikátu servera. Pomocník ním overí druhú stranu a otvorí konzolu Nexus.
2. V otvorenom Nexuse zadaj **Používateľské meno Ubuntu** a **Heslo Ubuntu** osobného účtu, ktorý bol pri inštalácii určený ako vlastník. Klikni na **Prihlásiť sa**. Môžeš použiť správcu hesiel. Pri priamom prístupe použi HTTPS s certifikátom overeným pre názov servera. Vo Windows môže overenie certifikátu zabezpečiť spúšťač podľa kroku 1. Pri výstrahe prehliadača pred certifikátom stránku zatvor. Po úspešnom prihlásení uvidíš osobný súhlas alebo už otvorený pracovný priestor.
3. Na obrazovke **Pred vstupom do Nexusu** si prečítaj upozornenie. Ak súhlasíš, osobne zvoľ **Odsúhlasiť riziko**. Výber **Odísť bez súhlasu** ponechá pracovné údaje zatvorené. Po prijatí otvor **Prvý rozhovor → Úvodné nastavenie** a pokračuj na [výber manažérov L0+, uzlov a spôsobu štartu](#5-vyber-manazerov-uzly-a-sposob-startu).

### Prihlásenie jednorazovým kódom

Túto možnosť použi, ak svoj účet otváraš iba kľúčom, má zamknuté heslo alebo si už dokončil prvotné nastavenie prístupu.

1. Klikni na **Použiť kód alebo spárovanie cez správcu**, ak je táto voľba zobrazená. Pre kód sa na Ubuntu prihlás ako vlastník inštalácie. Ak už máš osobný SSH prístup z povolenej súkromnej siete, na notebooku otvor terminál, zadaj `ssh -t meno@server` a v prihlásenom termináli spusti `nexus-pripojit` bez `sudo`. Použi prístup, ktorý server už povoľuje pre tvoje konto, vrátane hesla alebo osobného kľúča. Pri inštalácii cez `--owner` použi uvedeného vlastníka. Druhou možnosťou je osobné prihlásenie na miestnej konzole Ubuntu. Počas prvotného prihlasovania heslom si kód vyžiadaj príkazom `nexus-pripojit`. Po ukončení prvotného prihlasovania heslom pri ďalšom osobnom prihlásení na miestnej konzole Ubuntu systém ponúkne kód automaticky, ak ešte nemáš čakajúci kód alebo platnú reláciu. Pri VM použi obrazovku Ubuntu v Proxmoxe alebo jej nakonfigurovanú sériovú konzolu s osobným prihlásením. Pri fyzickom stroji použi jeho miestnu klávesnicu a obrazovku. Ak sa kód nezobrazil alebo potrebuješ nový, na tomto mieste zadaj **`nexus-pripojit`** ako svoj bežný používateľ. Zobrazí sa **26-znakový jednorazový kód** s platnosťou päť minút.
2. **V prehliadači na notebooku** nájdi obrazovku **Pripojiť tento prehliadač**. Do poľa **Jednorazový párovací kód** zadaj uvedených 26 znakov a zvoľ **Pripojiť prehliadač**. Kód zadávaj iba do tohto poľa. Ak vyprší alebo už bol použitý, vyžiadaj si v osobnom termináli vlastníka nový cez `nexus-pripojit`.

### Voliteľné párovanie cez povereného správcu alebo agenta

Agent použije správu servera, ktorú mu vlastník pridelil už na vytvorenie VM alebo na inštaláciu Ubuntu. Na novom serveri overí kanonický odtlačok ZIP-u, spustí štandardný inštalátor pre zvoleného osobného vlastníka a skontroluje verejný spojovací údaj. Na notebooku vlastníka otvorí toto vydanie v prehliadači cez `Open-Nexus.vbs`. Verejný údaj môže preniesť cez overený správcovský kanál.

Ak vlastník používa účet bez hesla alebo požiadal o spárovanie cez správcu, nechaj po inštalácii z Windows inštalátor otvorený. Na novej karte zvoľ **Použiť kód alebo spárovanie cez správcu**, ak sa zobrazí prihlasovací formulár. Potom klikni na **Skopírovať verejný údaj tejto karty**. V okne inštalátora otvor **Schváliť prvú kartu**, vlož údaj, porovnaj značky v oboch oknách a potvrď zhodu. V osobnom režime potvrdíš prístup ešte raz v natívnom okne OpenSSH a sudo. Pri úspechu sa pôvodná karta sama prepne na osobný súhlas. Pri vypršaní požiadaj o novú žiadosť v tej istej karte. Nainštalovaný server môže ďalej bežať.

Na obrazovke **Spárovanie cez správcu** vznikne žiadosť s číslom a odtlačkom. Agent prečíta oba údaje priamo z tejto konkrétnej karty na notebooku a porovná ich pri pridelení na správnej VM. V overenej správcovskej relácii na Ubuntu použije `sudo python3 -IB /opt/redimo-nexus/current/approve-first-device.py --request-id CISLO --fingerprint ODTLACOK`. Pri práci pod root vynechá sudo. Príkaz schvaľuje jediné zariadenie. Súkromnú časť kľúča vytvorí a použije prehliadač vo svojej pamäti. Nezatváraj ani neobnovuj kartu počas párovania. Ak päť minút uplynie, v tej istej karte vyžiadaj novú žiadosť a over oba nové údaje.

Po spárovaní sa karta sama prepne na **Pred vstupom do Nexusu**. Osobný súhlas a autorizáciu súkromného predplatného vykoná vlastník. Možnosť prvotného poverenia je dostupná počas prvých 24 hodín od vytvorenia novej databázy. Po prvom úspešnom pridelení alebo osobnom rozhodnutí sa možnosť prvotného poverenia uzavrie. Pracovná relácia prehliadača platí najviac osem hodín a po reštarte služby treba znovu overiť prístup. Pri neskoršom prihlásení môže vlastník použiť svoje osobné SSH spojenie alebo miestnu konzolu podľa postupu pre jednorazový kód vyššie.

**Ak už na notebooku používaš iný Nexus**, po dokončení inštalácie spúšťač otvorí nové pripojenie na voľnom miestnom porte. V otvorenom okne skontroluj, ktorý server nastavuješ. Pri opätovnom otvorení rovnakého overeného profilu spúšťač použije už bežiace spojenie.

**Návrat k nainštalovanému Nexusu.** Po reštarte Ubuntu otvor na notebooku **Open-ExistingNexus.vbs**. V okne **Otvoriť existujúci Nexus** zadaj adresu SSH a osobný účet pôvodného vlastníka. Pri prvom SSH spojení na tomto notebooku pridaj odtlačok SSH z dôveryhodnej obrazovky servera. Potvrď otvorenie. Windows zobrazí prihlásenie k pôvodnému účtu Ubuntu. Ak si Ubuntu pri overení adresy a certifikátu vyžiada oprávnenie správcu, skontroluj zobrazený úkon a potvrď ho. Otvorí sa prehliadač s overenou adresou. Rovnakú voľbu ponúka aj **Install-Nexus.vbs**.

Ak si prehliadač vyžiada nové spárovanie, zvoľ **Zobraziť osobný párovací kód**. Po prihlásení vlastníka zobrazí Nexus päťminútový kód v súkromnom okne. Prepíš ho do svojej karty a okno zavri. Heslá, súhlas a jednorazový kód zadáva osobne vlastník.

**Po obnove servera zo zálohy stará karta hlási iný odtlačok HTTPS.** Pri dočasnom certifikáte vytvorí Nexus po novom štarte služby nový certifikát. Na notebooku otvor **Open-ExistingNexus.vbs** a použi pôvodný účet Ubuntu. Pomocník cez overené SSH načíta aktuálnu adresu a odtlačok HTTPS. Ak používaš miestnu konzolu servera, jej nový spojovací údaj vlož do **Open-Nexus.vbs**. Pri zmene samotného kľúča SSH najprv porovnaj celý odtlačok s dôveryhodnou konzolou obnovenej VM alebo počítača. Pokračuj až po potvrdení jeho identity. Ak prehliadač upozorní na nedôveryhodný certifikát, okno s výstrahou zatvor.

**Vlastný dôveryhodný certifikát.** Správca môže pre súkromnú LAN nastaviť certifikát vystavený presne pre meno alebo IP adresu servera, verejný reťazec certifikátov a odkaz na súkromný TLS kľúč v lokálnom trezore. Notebook musí dôverovať vydávajúcej autorite. Pri konfigurácii použije správca nástroj `/opt/redimo-nexus/current/lan_tls_setup.py` s voľbami `configure IP SIET/CIDR --hostname MENO --cert VEREJNY-RETAZEC.pem --key-ref ODKAZ-V-TREZORE`. Zástupné hodnoty nahradí údajmi svojej siete. Po povolenom reštarte služby overí živú adresu a odtlačok cez `sudo python3 /opt/redimo-nexus/current/lan_tls_setup.py status`. Na notebooku potom otvor v prehliadači priamo potvrdenú adresu `https://MENO:8443/` podľa certifikátu. Po otvorení čerstvej inštalácie sa prihlás menom a heslom vlastníka Ubuntu. Pri návrate po dokončení nastavenia prístupu použi osobný kód. Pri vyhradenom mene a dôveryhodnom certifikáte môžeš pri zadávaní kódu zaškrtnúť **Povoliť návrat po reštarte iba v tejto otvorenej karte**. Ak služba reštartuje s tým istým certifikátom, karta overí spojenie znova. Táto možnosť platí najviac osem hodín od spárovania. Po stlačení F5, zatvorení karty, odpojení alebo zmene certifikátu potrebuješ nový osobný kód. Pri spojení cez spúšťač s dočasným certifikátom si po reštarte z konzoly over nový spojovací údaj. Tlačidlom **Odpojiť prehliadač** ukončíš jeho vlastnícku reláciu.

### Ako ukončiť prvotné prihlásenie heslom

Po uložení počtu manažérov, uzlov a voľby nového projektu alebo migrácie otvor v prvom rozhovore **Prístup z tohto zariadenia**. Klikni na **Overiť bežný vstup**. V tej istej karte zadaj čerstvý jednorazový párovací kód vlastníka z Ubuntu podľa postupu vyššie. Tlačidlom **Vrátiť sa k nastaveniu** môžeš overenie odložiť. Uložené voľby zostanú v Nexuse.

Po návrate klikni na **Dokončiť nastavenie prístupu**, ak chceš vypnúť prvotné prihlásenie heslom. Tento krok potvrdzuje prístup z tejto karty. Pri otvorení cez **Open-Nexus.vbs** pomocník na notebooku overí odtlačok certifikátu servera. Po strate osobnej relácie si na Ubuntu vyžiadaj nový kód alebo použi svoj osobný SSH vstup. Pri priamom HTTPS môže Nexus ponúknuť návrat po reštarte v pôvodnej otvorenej karte. Zatvorením alebo obnovením stránky sa jej dočasný podpisovací kľúč stratí.

### Voliteľná správa cez SSH

Ak si zvolil `--local-only` alebo už máš schválený SSH prístup, odomkni vlastný kľúč na notebooku podľa [návodu k SSH](KLUCE.html). Vo Windows v priečinku distribúcie spusti `wscript.exe .\Open-Nexus.vbs jana@nexus`. Použi skutočný účet a adresu servera. Pri inom systéme s Pythonom 3 použi `python3 open-nexus.py jana@nexus`. Spúšťač zaistí tunel, vyžiada si jednorazový vstup a otvorí prehliadač. Pri tejto ceste potvrdzuješ podpis osobného SSH kľúča. Pri verzii s Pythonom nechaj terminál otvorený a po práci spojenie ukonči klávesom Enter.

Pre už schválený SSH profil Windows podporuje samostatný súbor `%LOCALAPPDATA%\REDIMO\Nexus\ssh-config\nexus.conf`. Voliteľný pevný lokálny port zadáš napríklad cez `wscript.exe .\Open-Nexus.vbs jana@nexus 49160`. Stav tunela nájdeš pri hodinách pod **REDIMO Nexus**. Pravým tlačidlom otvor **Otvoriť konzolu** alebo **Odpojiť Nexus**. Pri chybe podpisovania over trezor, účet a odtlačok SSH servera. V spravovanom prostredí použi firemne schválený spôsob spustenia.

**Kontrola služby na serveri.** `systemctl is-active redimo-nexus.service` má vrátiť `active`. Požiadavka `curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18745/start` na Ubuntu overí lokálnu príručku výsledkom `200`. Dostupnosť LAN a vlastníckeho vstupu overíš až z notebooku cez kroky 1 až 4. Detaily lokálneho textového vyhľadávania sú v [návode k vektorovej databáze](VECTOR.md).

V hlavičke otvor ponuku **SK** a zvoľ jazyk konzoly. Vedľa nej je prepínač vzhľadu. Názvy vlastných projektov, správy a odpovede agentov ostanú v jazyku autora. Prejdi myšou nad zvonček a pod ikonou sa otvorí náhľad upozornení. Kliknutím alebo klávesom Enter ho necháš otvorený. Zavri ho klávesom Esc, tlačidlom **Zavrieť upozornenia** alebo kliknutím mimo neho. V pôvodnom formulári môžeš hneď pokračovať s rovnakými hodnotami. Upozornenie **Jeden uzol** môžeš označiť ako prečítané. Jeho farba a aktívny stav ostanú, kým Nexus neoverí ďalší samostatný aktívny uzol.

Kliknutím na notu zapneš generovanú hudbu. Počas práce reaguje na kliknutia, pohyb, posúvanie, klávesnicu aj otvorenie inej agendy. Prehrávanie pokračuje aj na pozadí, pokiaľ prehliadač alebo zariadenie kartu neuspí. Hudbu môžeš vypnúť notou a znova spustiť nastavením hlasitosti nad nulu.

### Prvý skúšobný import projektov

V osobnej konzole otvor **Projekty → Importovať strom projektov**. Na čistej inštalácii môžeš zvoliť **Použiť vymyslený príklad**. Tým sa vyplní miestny súbor na skúšku. Stlač **Skontrolovať bez uloženia** a prečítaj si, ktoré projekty vzniknú a akých majú rodičov. Ak súhlasíš, zaškrtni potvrdenie a stlač **Importovať projekty**. Po kontrole uložených údajov sa zobrazí rovnaký SHA-256 ako v náhľade. Tlačidlom **Otvoriť aktualizované projekty** prejdi do evidencie a otvor podprojekt alebo jeho rodiča.

Vlastný export ulož ako súbor UTF-8 JSON, napríklad:

```json
{"schema":1,"projects":[{"id":"zahrada","name":"Záhrada","parent":null},{"id":"sad","name":"Ovocný sad","parent":"zahrada"}]}
```

Jeden súbor môže mať najviac 64 KiB, jeden koreň a najviac 100 projektov vrátane koreňa. Každý projekt má vlastné stabilné ID (1 až 48 malých písmen anglickej abecedy, číslic alebo pomlčiek, začína písmenom), názov dlhý 1 až 160 znakov a rodiča v tom istom súbore. Súrodenci musia mať odlišné názvy. Zmenené poradie v súbore nemení obsahový odtlačok. Opakované potvrdenie rovnakého stromu zachová identitu projektov a históriu. Pri konflikte názvu alebo zdrojového ID import existujúci projekt neprepíše. Pri chybe počas zápisu databáza vráti celú túto dávku. Formát prenáša názvy a hierarchiu. Účty, oprávnenia, obsah rozhovorov a pripojené systémy si vyžadujú osobitný migračný krok.

### Voliteľný dizajnový katalóg

Po inštalácii je **Dizajnový katalóg** vypnutý a prázdny. Vlastník ho môže zapnúť po otvorení konzoly. Potrebuje ZIP a nezávislé potvrdenie schválenej verzie a jej odtlačku SHA-256, napríklad od správcu vydania cez už overený kanál. Údaj uvedený iba v samotnom ZIP-e nestačí na overenie pôvodu.

1. Na notebooku porovnaj odtlačok celého ZIP-u so schválenou hodnotou. Vo Windows otvor v priečinku s archívom PowerShell a spusti `Get-FileHash -Algorithm SHA256 -LiteralPath .\katalog.zip` s vlastným názvom súboru. V Ubuntu použi `sha256sum katalog.zip`. Porovnaj všetkých 64 znakov. Ak sa líšia, import zastav.
2. V menu otvor **Dizajnový katalóg**, vyber ZIP, zadaj schválenú verziu a jej SHA-256 malými písmenami. Pre samostatnú skúšku na čistej inštalácii môžeš namiesto súboru stlačiť **Použiť vymyslený príklad**. Ukážka obsahuje jeden projekt a jednu položku.
3. Stlač **Skontrolovať bez uloženia**. Náhľad spočíta projekty, overí väzbu každej položky na projekt a vypočíta SHA-256 obsahu. Po kontrole zaškrtni súhlas a stlač **Importovať a aktivovať**. Porovnaj odtlačok uloženého obsahu s náhľadom. Zopakovaním toho istého ZIP-u nevzniknú ďalšie položky.
4. Na návrat zvoľ predchádzajúcu uloženú verziu v časti **Zmeniť aktívnu verziu**. Ak katalóg nechceš používať, vyber **Vypnuté**. Potvrď voľbu a stlač **Použiť výber**. Uložené verzie zostanú v miestnej databáze.

### Nové vydania v upozorneniach

Na serveri kontroluje dostupnosť nového jadra časovač po štarte a každú noc. Otvor zvonček v hlavičke. V časti **Aktualizácie jadra** uvidíš výsledok kontroly. Pri novšom overenom vydaní sa zobrazí jeho číslo a upozornenie zostane aktívne až do potvrdenia inštalácie. Prečítanie upozornenia nemení verziu systému. O samotnej inštalácii rozhoduje vlastník cez bránu zmien.

Verejné vydanie dostane adresu HTTPS aj verejný overovací kľúč od vydavateľa už v inštalátore. Interný základ pred otvorením oficiálneho kanála zobrazí stav chýbajúceho zdroja. Pri výpadku siete alebo neplatnom podpise zostáva posledný overený výsledok uložený. Ak chce správca zopakovať kontrolu hneď, na Ubuntu spustí `sudo systemctl start redimo-nexus-update.service` a otvorí zvonček.

Správca môže na Ubuntu vypnúť kontrolu nových vydaní príkazom `sudo systemctl disable --now redimo-nexus-update.timer`. Nexus potom nové vydania sám nezisťuje, ale ručná kontrola cez `sudo systemctl start redimo-nexus-update.service` funguje aj naďalej. Pozor: inštalátor `setup-ubuntu.sh` tento časovač zapne pri každom spustení, ktoré dobehne, aj pri opakovanom spustení tej istej revízie. Ak chceš kontrolu mať vypnutú trvalo, po každom spustení inštalátora príkaz na vypnutie zopakuj. Znova ju zapneš príkazom `sudo systemctl enable --now redimo-nexus-update.timer`.

**Ak vydanie mení databázovú schému:** správca najprv overí podporovaný migračný postup pre konkrétnu východiskovú a cieľovú revíziu. `setup-ubuntu.sh` pri už nainštalovanej inej revízii skončí hlásením „Iné vydanie je už nainštalované.“ Záznam revízie ponechaj na mieste. Pred schválenou zmenou priprav konzistentný bod obnovy pre databázu, súbory a trezor v rovnakej verzii a over možnosť návratu. Ak nie je dostupný overený upgrade, na čistej skúšobnej VM možno skúsiť novú inštaláciu až po potvrdení vlastníka, že netreba preniesť žiadne reálne údaje. Pri opakovanej čistej skúške na tej istej VM môže správca ponechať pôvodný systémový disk odpojený ako bod návratu. Po overení nezávislej zálohy vytvorí samostatný zapisovateľný disk zo snímky čistého Ubuntu. VM riadne vypne, pripojí len nový systémový disk a overí poradie štartu. Po spustení skontroluje názov servera, jeho SSH odtlačok a znova pridá overenú verejnú časť kľúča notebooku, ak vznikla až po vytvorení snímky. Pred odovzdaním porovná vydanie podávané konzolou s overeným ZIP-om. Ak skúška zlyhá, zastav zápisy do novej inštancie, obnov overený pôvodný stav a pred pokračovaním skontroluj prihlásenie vlastníka a údaje.

## 5. Vyber manažérov, uzly a spôsob štartu

Po prvom otvorení si prečítaj upozornenie o možnej nevratnej strate dát. Ak súhlasíš s pokračovaním, potvrď ho osobne. Ak si ešte neoddelil dáta alebo neoveril zálohu, môžeš odísť a vrátiť sa po príprave. Potom v **Prvom rozhovore** otvor **Úvodné nastavenie**. Po návrate do konzoly sprievodca pokračuje pri najbližšom nepotvrdenom kroku.

1. **Manažéri L0+.** Vyber počet manažérov a pokračuj. Pre každého sa otvorí vlastný krok. Vyber poskytovateľa, skontroluj dostupnosť jeho oficiálnej aplikácie a zvoľ spôsob pripojenia. Účet môžeš pripojiť hneď alebo pripojenie odložiť. Potvrdením uložíš dané miesto v zostave. Po poslednom manažérovi nasledujú uzly. Odporúčaná zostava má tri miesta. Pri nedostatku hlasov sa úkon s predpísaným kvórom pozastaví. Pri nezhode o závažnej zmene rozhoduje CEO.
2. **Uzly mozgu.** Odporúčané sú tri nezávislé zariadenia. Jeden uzol stačí na štart, jeho výpadok však zastaví prácu. Pri dvoch uzloch bez nezávislého svedka treba pri nejasnom rozdelení siete zastaviť zápisy. Panel **Ako pripraviť ďalšie uzly** vysvetľuje prípravu. Zvolený počet sa uloží ako plán. Overený počet sa zmení až na základe dôkazu o stave uzlov. Automatické rozšírenie a prevzatie práce po výpadku sú vo vývoji.
3. **Spôsob štartu.** Vyber **Začať s novým projektom** alebo **Pripraviť migráciu**. Tým sa pôvodný rozhovor premenuje na **Koordinácia ekosystému**. CEO v ňom pokračuje so svojimi manažérmi L0+ a má k dispozícii celú doterajšiu históriu. Panel **Správa manažérov L0+** sa zbalí. Rozbaľ ho, keď potrebuješ pripojiť odložený účet alebo upraviť zostavu. Pri príprave migrácie si otvor prvé zadanie a skontroluj jeho text aj vybraných manažérov.

### Príprava druhého uzla

1. **Vyber cieľ so správcom.** Pre ďalšiu kópiu priprav čistú VM na inom fyzickom serveri s vlastným úložiskom, prístupom ku konzole a schválenou súkromnou sieťou. Pre skúšku počítaj so 4 virtuálnymi jadrami, 4 GiB pridelenej RAM, 128 GiB disku a procesorom x86-64-v2. Správca overí dostupnú kapacitu aj zálohu. Dve VM na jednom hostiteľovi sa pri jeho výpadku zastavia spolu.
2. **Priprav iba Ubuntu.** Postupuj podľa [vytvorenia VM](START-VM.html#1a-virtualny-server-v-proxmox-ve) a [dokončenia Ubuntu](START-VM.html#2-dokonci-ubuntu-a-priprav-pristup-zo-svojho-nb-pc). Použi nový disk, vlastný názov a privátnu adresu. Pri vyhradenom fyzickom počítači otvor [prípravu PC/NB](START-PC.html#1b-ubuntu-priamo-na-fyzickom-pc-nb). Po prihlásení do Ubuntu sa tu zastav. Spustenie inštalátora jadra na druhom stroji by vytvorilo ďalší samostatný Nexus.
3. **Over dostupnosť.** Ak správca povolil SSH na porte 22, z notebooku v tej istej schválenej sieti otvor PowerShell a spusti `Test-NetConnection -ComputerName (Read-Host 'Privátna adresa nového Ubuntu') -Port 22`. Výsledok `TcpTestSucceeded : True` potvrdí dostupnosť portu. Totožnosť servera skontroluj cez [porovnanie odtlačku SSH](KLUCE.html#sparuj-notebook-so-svojim-ubuntu-cez-ssh). Pri neúspechu nech správca skontroluje adresu, stav SSH a prístup zo súkromnej siete. Ak vzdialenú správu nepoužívaš, over miestne prihlásenie v konzole VM a dostupnosť po sieti nech overí jej správca.
4. **Odovzdaj správcovi pripravený cieľ.** V prvom rozhovore môžeš uviesť, že druhé Ubuntu je pripravené, aký druh prístupu bol overený a kto má konzolu pre prípad obnovy. Replikácia, pripojenie do kvóra a skúška prevzatia služieb sú ešte samostatné kroky. V tejto verzii sa po príprave VM zachová pôvodný mozog aj jeho upozornenie.

### Kalendár platieb a predplatné agenta

V osobnej konzole otvor **Agenti → Predplatné agenta**. Ak má agent pridelené miesto, otvorí sa plán pripojený práve k tomuto miestu. Pri **Upraviť plán** zadaj názov, cenu za obdobie, trojpísmenový kód meny, obdobie a dátum očakávanej platby. Skontroluj údaje, potvrď voľbu a stlač **Uložiť plán**. Ak agent ešte nemá pridelené miesto, nájdeš tu vysvetlenie a návrat do celého kalendára.

V hlavnom menu **Kalendár platieb** môžeš pridať aj samostatné predplatné. Prehľad za najbližších 30 dní používa najbližší známy dátum obnovy, prípadne koniec obdobia. Sumy sú oddelene za každú menu. Každé predplatné sa počíta raz, aj keď má viac miest. Dátum po úhrade môžeš aktualizovať. Doložená úhrada pochádza zo samostatnej evidencie platieb. Uloženie plánu neodpíše peniaze a nezmení prístup ani limit agenta.

### Pripoj prvý Codex cez predplatné ChatGPT

Po osobnom prijatí rizika sa otvorí **Prvý rozhovor** s panelom **Úvodné nastavenie**. Ak práve čítaš online návod v tej istej spárovanej karte, klikni pod jeho nadpisom na **Späť do pracovného priestoru Nexus**. Pri návode otvorenom zo súboru na notebooku sa vráť do pôvodnej karty Nexusu. Ak jej relácia vypršala, prístup obnov podľa kroku 4.

1. Vyber počet manažérov a klikni na **Nastaviť manažérov**. Pri prvom mieste v poli **Poskytovateľ** vyber Codex. V poli **Spôsob pripojenia** zvoľ **Účet ChatGPT**.
2. Ak vidíš **Nainštalovať oficiálnu aplikáciu**, klikni na toto tlačidlo a počkaj, kým server dokončí prípravu. Túto možnosť uvidíš aj vtedy, keď pri inštalácii jadra dočasne zlyhalo stiahnutie Codexu. Potom klikni na **Prihlásiť cez ChatGPT** a na **Otvoriť prihlásenie**. Na stránke OpenAI osobne skontroluj účet s prístupom ku Codexu a potvrď jednorazový kód zobrazený v Nexuse.
3. Vráť sa do pôvodnej karty. Stav sa obnoví automaticky. Keď uvidíš **Relácia je pripravená.**, klikni na **Potvrdiť manažéra**. Sprievodca otvorí ďalšie miesto alebo výber počtu uzlov. Pripojenie účtu a odoslanie prvej úlohy potvrdzuješ samostatne.

Ak počas prihlasovania vypadne spojenie, nechaj pôvodnú kartu otvorenú. Po návrate spojenia Nexus automaticky overí stav aj vtedy, keď si medzitým obnovil kartu a vidíš sprievodcu na rovnakom mieste. Ak vidíš **Prihlásenie sa nepodarilo. Môžeš ho skúsiť znova.**, môžeš spustiť nové prihlásenie. Ak sa zobrazí **Platnosť prihlásenia vypršala. Môžeš ho začať znova.**, klikni opäť na **Prihlásiť cez ChatGPT**, otvor nový odkaz a potvrď nový kód.

### Terminál Ubuntu nad rozhovorom

Po prihlásení do Nexusu a odsúhlasení rizika sa pripraví prvé okno. Klikni na kryštálovú ikonu terminálu na pravom okraji rozhovoru. Ak si Ubuntu vyžiada prihlásenie, použi svoj osobný účet. Po prihlásení môžeš overiť meno svojho účtu príkazom `whoami` a meno servera príkazom `hostname`.

**+** otvorí ďalšie okno na tom istom serveri. Kliknutím na kartu sa doň prepneš. Každé okno má vlastný pracovný adresár a bežiace príkazy. Jeho názov preberá Nexus z Ubuntu. **Ceruzka** umožňuje zadať vlastný názov. Potvrď ho klávesom Enter. Ak pole vyprázdniš a potvrdíš, karta bude znova používať názov z Ubuntu.

**Šípka na okraji panela** zasunie terminál a vráti ťa k rozpísanej správe. Pri ďalšom otvorení nájdeš tie isté okná aj rozbehnuté príkazy. **×** ukončí vybrané okno. Pred jeho ukončením ulož svoju prácu. Keď zavrieš posledné okno, ďalšie môžeš otvoriť cez **+**.

Po príprave osobného terminálu zostávajú príkazy spustené na serveri aj po obnovení stránky, zatvorení Chrome alebo odhlásení z Nexusu. Prihlás sa znova tým istým účtom. V rozhovore nájdeš svoje karty a môžeš sledovať výsledok v pôvodnom okne. Vypnutím alebo reštartom servera sa bežiace procesy ukončia.

Ak sa zobrazí hlásenie o nedostupnosti, môžeš v rozhovore ďalej pracovať. Na osobnú konzolu sa dostaneš aj priamo pri počítači, cez konzolu svojej VM alebo cez už nastavené SSH. Vo Windows môžeš zo svojho inštalačného balíka otvoriť **Open-ClaudeCode.vbs**, ak chceš pracovať s Claude Code cez svoje SSH pripojenie.

**Jednorazová príprava servera.** Vo Windows pri inštalácii môžeš začiarknuť **Pripraviť terminál Ubuntu pre Nexus**. Ak ho ešte len inštaluješ z konzoly Ubuntu, zvoľ `bash instalovat.sh --with-terminal`. Na už nainštalovanom vydaní s touto funkciou môže správca spustiť `sudo bash /opt/redimo-nexus/current/install-cockpit-terminal.sh`. Tým pre účet vlastníka pripraví Cockpit a tmux z balíkov Ubuntu. Pri prechode zo staršieho vydania najprv dokonči prácu v pôvodných oknách. Nové okná potom zostanú spustené aj počas odhlásenia.

Správca pripraví dve súkromné webové adresy na tom istom serveri, jednu pre Nexus a druhú pre terminál. Jednou z nich môže byť už používaná IP adresa. Certifikát musí platiť pre obe adresy a prehliadač mu musí dôverovať. K nastaveniu [vlastného HTTPS certifikátu](#prvy-vstup-cez-sukromnu-lan) doplní voľbu `--terminal-host MENO-TERMINALU`. Zástupný názov nahradí skutočným súkromným menom. Obe adresy používajú existujúci port 8443. Po aktivácii otvor Nexus cez jeho vlastnú HTTPS adresu a vyskúšaj záložku.

### Diktovanie a prílohy v prvom rozhovore

**Pamäť pre diktovanie.** Pred inštaláciou spusti v Ubuntu `free -h`. V riadku `Mem:` ukazuje stĺpec `total` pamäť, ktorú Ubuntu vidí, a `available` odhad pamäte dostupnej pre ďalšiu prácu. Pri jednej krátkej slovenskej nahrávke potreboval samotný prepisovací program na načítanie modelu až **1,67 GiB** a pri prepise až **2,13 GiB**. Je to príklad z jedného merania. Nechaj rezervu pre Ubuntu, databázu a ďalšie bežiace služby. Pri VM kontroluj hodnoty priamo v Ubuntu počas bežnej záťaže. Nastavené maximum VM môže byť vyššie než pamäť, ktorú má práve pridelenú. Ak rezerva nestačí, nainštaluj Nexus s voľbou `--without-dictation` a diktovanie doplň po pridelení ďalšej pamäte.

Miestny slovenský prepis na serveri sa nainštaluje pri prvej inštalácii spolu s Nexusom a je aktívny od prvého spustenia. Ak ho nechceš, použi `sudo bash setup-ubuntu.sh --without-dictation`. Po prihlásení môžeš v prvom aj projektovom rozhovore stlačiť mikrofón; v prehliadači treba povoliť len mikrofón. Ak slovenský prepis chýba, napríklad po inštalácii s `--without-dictation` alebo keď sa ho pri inštalácii nepodarilo stiahnuť, zvoľ **Schvaľujem stiahnutie a prípravu prepisu**. Potrebuješ pripojenie na stiahnutie, aspoň 3 GiB voľného disku a pamäť podľa merania vyššie. Počas prípravy môžeš písať. Keď Nexus overí model, ďalším stlačením mikrofónu začneš diktovať. Správca môže modul doplniť aj cez `sudo bash /opt/redimo-nexus/current/install-dictation.sh --enable`. Pre inštaláciu bez internetu môže správca na serveri vopred pripraviť koreňom vlastnenú vyrovnávaciu pamäť `/var/cache/redimo-nexus/dictation/wheels` a `/var/cache/redimo-nexus/dictation/model` s balíkmi a modelom presne podľa odtlačkov vydania. Schválením v rozhovore sa potom použijú tieto miestne súbory. Na rozpoznávanie Nexus používa lokálny faster-whisper a overenú konverziu modelu Whisper. Nahrávka sa spracuje v pamäti. V prehliadači klikni na mikrofón, povoľ ho pre danú stránku a nadiktuj najviac 30 sekúnd. Prepis môžeš upraviť pred odoslaním.

Sponkou pripojíš najviac tri neprázdne súbory ľubovoľného formátu, spolu do 1 MiB. Pri chýbajúcej čítačke preskúmaj požiadavku v rozhovore. Pri známom balíku uvidíš konkrétnu verziu a zdroj. Po schválení môže správca prevziať plán zmeny, vykonať ho cez bránu a tlačidlom **Overiť znovu** otestovať pôvodnú prílohu. Pri neznámom formáte môžeš samostatne povoliť zistenie vhodnej čítačky.

Pri koncepte pre konkrétneho agenta sa zobrazí stav doručenia. Pre prvú živú úlohu je v tomto vydaní pripravené všeobecné zadanie migračného plánu. Na odovzdanie súkromného textu a obsahu príloh externému poskytovateľovi potrebuje inštalácia schválené pravidlá ochrany údajov a projektové oprávnenie na export.

Pri inštalácii diktovania bez internetu má správca vopred pripraviť `python3-venv` so závislosťami pre Ubuntu 24.04, `libseccomp2`, adresár s overenými balíkmi Python a adresár modelu. Použije `sudo bash /opt/redimo-nexus/current/install-dictation.sh --enable --offline /cesta/wheels /cesta/model`. Inštalátor porovná bajty s odtlačkami v balíku Nexus a overí spustenie modelu pod účtom služby.

### Kto môže prevziať úlohu

V pracovnom priestore otvor **Agenti**. Pri manažérovi alebo pracovníkovi si pozri stav, čas posledného overenia a limity pripojeného účtu. Hodnota **0 % využitia** má zmysel iba s platným meraním. Ak údaj chýba, Nexus zobrazí **Bez údaja**. Pri rôznych časových oknách môže mať účet kapacitu na nasledujúcich päť hodín a súčasne vyčerpaný týždenný limit.

Pred zadaním práce skontroluj aj príslušnosť k rozhovoru. Pri chýbajúcom overení nechaj úlohu čakať, prípadne zvoľ iného oprávneného pracovníka so známou kapacitou. Pri zadaní viacerým manažérom zachovaj požadovaný počet rozhodnutí. Text si môžeš uložiť do miestneho rozhovoru aj počas výpadku. Skutočné prevzatie práce potvrdzuje až odpoveď alebo potvrdenie konkrétneho agenta.

### Účet poskytovateľa

Pri bežnej inštalácii s internetom Nexus stiahne oficiálny Claude Code priamo od Anthropic a overí podpis vydania aj kontrolný súčet programu. Vo Windows je voľba **Stiahnuť a nainštalovať Claude Code od Anthropic** vopred začiarknutá. Ak si ju vypol alebo počas sťahovania vypadla sieť, voľbou **Nainštalovať oficiálnu aplikáciu** v prvom rozhovore prípravu zopakuješ.

**Ako pripojím Claude cez predplatné ako manažéra L0+?**

1. V **Prvom rozhovore** vyber **Claude** a spôsob **Osobné alebo firemné predplatné v termináli manažéra**. Ak si Claude preskočil, pri jeho účte zvoľ **Spravovať účet · Claude**. Rozpísaná správa ostane v rozhovore.
2. Klikni na **Otvoriť Claude Code**. Ak si terminál vyžiada prihlásenie do Ubuntu, použi meno a heslo svojho účtu na serveri.
3. Pri prvom spustení si môžeš vybrať vzhľad terminálu. Na obrazovke **Select login method** vyber **Claude account with subscription**. Otvor odkaz z Claude Code a prihlás sa u Anthropic osobným alebo pracovným účtom s prístupom k Claude Code. Ak si aplikácia vyžiada potvrdzovací kód, vlož ho do jej terminálu.
4. V Claude Code si príkazom `/status` skontroluj účet. Zasuň panel šípkou a vráť sa do prvého rozhovoru. Nexus zobrazí stav prihlásenia. Pri spoločnej úlohe si môžeš osobitne skontrolovať, či ju Claude prevzal.

[Prihlásenie v Claude Code](https://code.claude.com/docs/en/authentication)

Na stránke manažéra vyber poskytovateľa a spôsob pripojenia. Ak na uzle chýba podporovaná aplikácia, použi **Nainštalovať oficiálnu aplikáciu**. Príprava prebehne na serveri a stav sa obnoví v tej istej karte. Server potrebuje odchádzajúce HTTPS spojenie na stiahnutie aplikácie a na spojenie s poskytovateľom.

| Zvolený prístup | Čo urobíš na notebooku |
|---|---|
| Účet alebo predplatné s kódom zariadenia | Otvor odkaz z Nexusu, skontroluj účet a jednorazový kód a potvrď ho u poskytovateľa. Po návrate do Nexusu skontroluj výsledok. Pri Meta sa samostatne overí aj nárok na predplatné. |
| API kľúč poskytovateľa, napríklad Mistral | Po výbere **Kľúč Mistral pre Vibe** otvor konzolu tohto poskytovateľa. Vyber fakturačný účet, vlož kľúč a zadaj ID modelu dostupného v tomto účte. Po potvrdení môže krátka skúška spotrebovať kredit. Po reštarte služby treba API účet znovu pripojiť. |
| Členský kľúč Kimi | Vyber metódu pre členstvo Kimi Code. Pred potvrdením skontroluj členský plán. Samostatnú fakturáciu Moonshot Open Platform vyber iba pri použití jeho API kľúča. |
| Cerebras – oficiálne SDK | Použi **Nainštalovať oficiálne SDK Cerebras**, potom zadaj svoj kľúč a model Cerebras. Jedno potvrdenie povoľuje overenie modelu. Plán odošleš osobitne. |
| Priame použitie u poskytovateľa | Sprievodca zobrazí oficiálny návod a stav podpory úloh v Nexuse. Ak konkrétny spôsob nespracuje zadanie z pracovného priestoru, môžeš účet odložiť alebo zvoliť iného manažéra. |

Ak tvoj poskytovateľ chýba, pri výbere manažéra otvor **Chýba poskytovateľ?**. Zadaj názov a podľa potreby HTTPS adresu oficiálnej dokumentácie. Uložený návrh sa zobrazí ako **Nepripojený · čaká na overenie konektora**. Kľúč do návrhu nepatrí.

1. Pri pripojení skontroluj názov aplikácie, svoj účet, fakturáciu a zvolený model. Overenie účtu a odoslanie plánu sú dva samostatné kroky.
2. Ak si vybral viacerých manažérov, otvor **Prvé spoločné zadanie**. Uvidíš znenie úlohy a stav každého manažéra v poradí, ktoré si zvolil. Pri chýbajúcom účte klikni na **Spravovať účet** v jeho riadku. Náhľad si môžeš otvoriť aj cez **Zobraziť prvé zadanie** pri pripojenom účte. Otvorenie náhľadu nič neodošle. Ak vidíš **Spoločné odovzdanie práce zatiaľ nie je dostupné**, zadanie stále čaká.
3. Ak si vybral jediného manažéra, otvor **Prejsť k zadaniu migrácie** a pri pripravenom účte **Zobraziť prvé zadanie**. Prečítaj si text a skontroluj meno na tlačidle **Odoslať zobrazené zadanie agentovi**. Kliknutím odošleš zobrazený text tomuto poskytovateľovi.
4. Sleduj **Hlavný cieľ**. Po doručení odpovede si plán prečítaj v časti **Rozhovor CEO** vpravo. Históriu môžeš posúvať pri stále dostupnom poli na správu. Na telefóne ťa k nemu presunie **Prejsť na rozhovor**. Ak agent na konci výslovne položí otázku vlastníkovi, nájdeš ju aj pri cieli. Pri potrebe ďalšieho názoru vyber iného poskytovateľa. Pokus a odpoveď zostávajú v MariaDB po zatvorení notebooku. Stav **Výsledok nepotvrdený** môže znamenať aj prerušenie po prijatí požiadavky poskytovateľom. Opätovné odoslanie sa vykoná až po tvojom kliknutí a môže opätovne spotrebovať kredit.
4. Odpojenie ukončí miestny prístup Nexus. Úplné odvolanie oprávnenia vykonáva vlastník aj u poskytovateľa. Stav pripojenia poskytovateľa po reštarte over priamo v prvom rozhovore. Prístup do konzoly a platnosť prihlásenia u poskytovateľa sa overujú samostatne. Pred ostrým prevzatím treba pre každú agendu overiť zdrojové oprávnenia, mapovanie, skúšobný import, obnovu a samostatne schváliť prechod zápisov.

V prvom rozhovore môžeš otvoriť príručku manažéra aj pri založení nového projektu. Prečítanie príručky neodošle zadanie. Pri migrácii zobrazí náhľad celú verejnú príručku aj presnú otázku pre poskytovateľa. Až potvrdením náhľadu povolíš toto odoslanie. Po aktualizácii, ktorá zmení zadanie, otvor náhľad znova. Pôvodný text už uložených pokusov zostáva v rozhovore.

## 6. Over výsledok a odovzdaj ho

Cieľ sa odvodzuje zo skutočne prideleného zadania. Cez **Upraviť cieľ** môžeš uložiť smerovanie vlastníka. Pri rozpracovanej úlohe zostane viditeľné, na čom už agent pracuje. **Použiť cieľ zo zadania** obnoví automatické zobrazenie.

V riadku **Adresát:** nad poľom na správu zaškrtni manažérov, ktorých chceš osloviť. Ak chceš správu uložiť iba do rozhovoru, nechaj všetky políčka prázdne. Keď sa vybraný manažér medzitým odpojí, rozpracovaný text aj prílohy zostanú vo formulári a výber môžeš upraviť. Pri uloženej menovitej správe uvidíš adresátov. Prevzatie úlohy poskytovateľom sa overuje samostatne.

Vo vlákne **Koordinácia ekosystému** napíš krátku správu a klikni na **Odoslať správu**. Tým sa pridá do lokálnej histórie. Otvor **Projekty**, vytvor **Moja prvá skúška**, do jeho vlákna napíš druhú správu. Zavri spojenie a otvor ho znova. Prvá správa musí byť v koordinačnom vlákne, druhá v príslušnom projekte. Po dohodnutom reštarte skúšobného servera over aj automatický štart, nové prihlásenie a obidve správy. Agent zapíše výsledok každej skúšky, overenú verziu a spôsob obnovy. Táto skúška overuje vlastnícku konzolu. Plné prevzatie ekosystému bude navyše vyžadovať živých L0+, prvé zadanie migrácie, prevzatie agend, obnovu a skúšky profilov 1/2/3 podľa ARCHITEKTURA.md.

Pozor, vlákna sa volajú podobne. „Koordinácia ekosystému“ je tvoj prvý rozhovor, v ktorom robíš skúšku. Pracovná relácia Codexa je v rozhovore „Koordinácia“ s popisom „Systémové vlákno projektu REDIMO Nexus.“. Codexovi preto píš tam, samostatnou správou, v ktorej je jediným adresátom.

| Ak vidíš | Ako pokračovať |
|---|---|
| SSH nepozná server alebo sa zmenil odtlačok | Porovnaj adresu a odtlačok cez konzolu správneho stroja. Po zmene servera nech jeho identitu potvrdí vlastník. |
| Existujúca schéma alebo kolízia systémového účtu | Zastav inicializáciu, zisti vlastníka existujúcich údajov a vyber čistú inštanciu alebo plán riadenej migrácie. |
| Konzola Ubuntu nevydala jednorazový kód | Prihlás sa osobne pod pôvodným účtom vlastníka na miestnej konzole alebo cez interaktívne SSH z povolenej siete. Po inštalácii obnov prihlásenie, over meno cez `whoami` a spusti `nexus-pripojit`. |
| Databáza dočasne nedostupná | Správca overí `systemctl status mariadb redimo-nexus`. Po obnovení DB zopakuj pôvodnú požiadavku. |
| Poskytovateľ odmieta prístup | Skontroluj zvolený účet, oprávnenia, model, región a kredit. Ak prihlásenie cez ChatGPT zlyhá alebo kód vyprší, zvoľ znova **Prihlásiť cez ChatGPT** a na stránke OpenAI potvrď nový kód. |


### Pravidlá a návody v prvom rozhovore

Otvor **Ako spravovať ekosystém**. Vyber tému podľa úlohy. Pri každej nájdeš stav funkcie a revíziu návodu z miestnej DB. Pravidlá zahŕňajú kvórum, schvaľovanie obnovy, evidenciu limitov a prijatie modelového projektu. Potvrdené znenie zadania pre poskytovateľa sa zobrazuje samostatne.

V hlavnej ponuke otvor **Prehľad ekosystému**. Zobrazí aktívne upozornenia, výsledok kontroly aktualizácií a stav evidencie indexovania malých projektových príloh TXT a MD. Zhodu určuje porovnanie uložených odtlačkov. Pravidlá a návody môžeš vyhľadať podľa názvu alebo obsahu. Údaje pochádzajú z miestnej databázy.
