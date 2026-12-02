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

**Čo si priprav.** Potrebuješ server alebo vyhradený počítač s procesorom Intel alebo AMD x86-64, napájanie, sieťový kábel alebo funkčnú spravovanú sieť, internet na stiahnutie programov a dôveryhodný ZIP Nexusu. Pre prvú malú inštaláciu môžeš vychádzať zo zostavy so 4 procesorovými jadrami, 4 GiB pamäte a 128 GiB disku. Je to východisko pre skúšku jedného uzla. Veľkosť dát, indexovanie a lokálne diktovanie ovplyvňujú potrebnú kapacitu.

[Ako vytvoriť kľúč, pripojiť notebook a pripraviť obnovu](KLUCE.html)

**Kde skončíš.** Na Ubuntu pobežia databáza MariaDB, miestny trezor OpenBao, textové vyhľadávanie Qdrant a konzola Nexus. V prehliadači na svojom počítači si vyberieš manažérov, počet uzlov a nový projekt alebo prípravu migrácie. Na prvú skúšku stačí prázdny projekt. Prihlásenie k platenému účtu môžeš odložiť.

## Ak tým poveruješ agenta

Odovzdaj mu tento návod a zadanie: „Priprav mi jeden Ubuntu Server 24.04 LTS x86-64 podľa START.md. Najprv mi ukáž cieľ, zvolený disk, sieť a návrh prístupu. Po mojom potvrdení priprav systém, nainštaluj Nexus a spolu so mnou over prvý projekt a správu z môjho prehliadača. Zapíš iba verziu, výsledky a otvorené kroky.“

Agent si vyžiada výber VM alebo fyzického počítača, názov zariadenia, správcu, sieť a cieľové úložisko. Môže vykonať autorizované kroky cez už schválený prístup. Vlastník osobne potvrdí prípadné vymazanie konkrétneho disku, pridelí administrátorské oprávnenie, zadá svoje prihlásenie a schváli nové zariadenie. Heslá, súkromné kľúče, MFA a jednorazové odkazy patria do osobného prihlasovacieho rozhrania. Agentovi stačí výsledok kroku. Správca obnovy musí mať nezávislý prístup ku konzole VM alebo fyzickému serveru.

## 1. Priprav obraz Ubuntu na svojom NB/PC

1. Vytvor prázdny priečinok pre Ubuntu. Na stránke vydania vyber súbor s koncovkou `live-server-amd64.iso` z radu **24.04 LTS** pre 64-bitový procesor Intel alebo AMD. Z tej istej stránky do priečinka ulož aj `SHA256SUMS` a `SHA256SUMS.gpg`. Archív Nexus nechaj osobitne pre krok 3. [Oficiálne súbory Ubuntu 24.04](https://releases.ubuntu.com/24.04/)
2. Over podpis zoznamu súčtov. Ak máš Ubuntu alebo Ubuntu vo WSL, otvor terminál v priečinku s tromi súbormi a spusti nasledujúci príkaz. Vo Windows s už nainštalovaným Ubuntu WSL môžeš v tomto priečinku otvoriť PowerShell a spustiť `wsl -d Ubuntu-24.04`; aktuálny priečinok over príkazom `ls`. Očakáva sa platný podpis vydavateľa Ubuntu CD Image a úspešný návrat príkazu.

   ```sh
   gpgv --keyring /usr/share/keyrings/ubuntu-archive-keyring.gpg SHA256SUMS.gpg SHA256SUMS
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
3. Klikni **Create VM**. Na karte **General** zadaj voľné VM ID a názov, napríklad `nexus-pilot`. Na **OS** vyber nahraté Ubuntu ISO a typ Linux. Na **System** pre prvú skúšku ponechaj kompatibilné predvolené hodnoty. Na **Disks** vytvor nový virtuálny disk. Ako úvodné dimenzovanie pilotnej konzoly použi **128 GiB disku, 4 virtuálne CPU a 4096 MiB RAM**; import dát a indexovanie budú vyžadovať vlastné meranie. Na **Network** vyber bridge vedúci do schválenej siete a prípadný VLAN tag podľa správcu.
4. Na **Confirm** over, že VM má iba nový virtuálny disk. Zdieľané priečinky a priame pripojenie fyzického disku sprístupňujú údaje z hostiteľa. Pre prvú skúšku ich nechaj odpojené. Porovnaj uzol, VM ID, úložisko, veľkosť a sieť s dohodnutým cieľom. Dokonči vytvorenie. Vyber VM → **Start** → **Console**. Prvým výsledkom má byť inštalátor Ubuntu. Ak sa neotvorí, skontroluj pripojené ISO a **Options → Boot Order**. Pokračuj krokom 2 nižšie. Agent zaznamená VM ID a umiestnenie disku pre prípad obnovy.

## 1B. Ubuntu priamo na fyzickom PC/NB

1. Priprav napájanie, sieť (najjednoduchšie Ethernet), prístup ku klávesnici a obrazovke a prázdny USB kľúč s väčšou kapacitou než ISO. Na PC/NB potvrď model a kapacitu interného disku. Ak na ňom majú zostať existujúce dáta alebo systém, použi samostatný prázdny disk alebo zvoľ VM. Zálohu potrebných dát over ešte pred štartom inštalácie.
2. **Na pracovnom Windows NB/PC** spusti Rufus z oficiálneho zdroja. V **Device** vyber podľa názvu a kapacity správny USB kľúč. Cez **SELECT** vyber overené Ubuntu Server ISO. Pre bežný novší stroj s UEFI použi kompatibilnú kombináciu GPT/UEFI. Stlač **START**, pri ponuke spôsobu zápisu Ubuntu vyber odporúčaný ISO režim a potvrď prepísanie presne tohto USB kľúča. Po stave **READY** ho bezpečne vysuň. [Rufus](https://rufus.ie/) · [Postup Ubuntu pre Windows](https://ubuntu.com/tutorials/create-a-usb-stick-on-windows)
3. **Na cieľovom PC/NB** vlož USB a otvor jednorazovú ponuku štartu (často F12, Esc alebo kláves uvedený výrobcom). Skontroluj, že záložné a externé dátové disky sú odpojené. Vyber USB v režime UEFI a potom inštaláciu Ubuntu Server. Ak USB v ponuke chýba, over dokončenie zápisu a režim zavedenia. Pokračuj krokom 2. Pri notebooku ešte pred trvalou prevádzkou otestuj správanie po zatvorení veka a návrate napájania.

## 2. Dokonči Ubuntu a priprav prístup zo svojho NB/PC

1. V konzole VM alebo na obrazovke fyzického počítača vyber jazyk, klávesnicu a **Ubuntu Server**. V sieti skontroluj adresu z DHCP alebo nastav údaje pridelené správcom. Pokračuj až s funkčnou cestou do vlastnej siete a prístupom k repozitárom Ubuntu. Proxy vypĺňaj, ak ho sieť vyžaduje.
2. Obrazovka úložiska rozhoduje o tom, ktoré údaje inštalátor Ubuntu prepíše. Ak disk nevieš jednoznačne určiť, vráť sa späť a skontroluj ho. Pri prázdnej VM vyber jej nový virtuálny disk. Pri fyzickom PC/NB porovnaj model a kapacitu interného disku. Voľbu **Use an entire disk** potvrď iba pre disk, ktorý vlastník výslovne určil na prepísanie. V súhrne ešte raz skontroluj cieľ. [Sprievodca inštaláciou Ubuntu Server](https://documentation.ubuntu.com/server/tutorial/basic-installation/)
3. Vytvor osobný účet správcu a názov zariadenia. V návode je príklad účtu `jana` a servera `nexus`. Heslo zadá vlastník. Vyber **Install OpenSSH server**. Ak ešte nemáš verejný SSH kľúč, dokonči inštaláciu a prihlás sa do konzoly Ubuntu. Kľúč vytvoríš v nasledujúcom kroku na notebooku.
4. Dokonči inštaláciu, odpoj ISO z virtuálnej mechaniky alebo vytiahni USB na výzvu a reštartuj. Prihlás sa **v konzole servera** a spusti `cat /etc/os-release`, `uname -m`, `hostname -I` a `systemctl is-active ssh.socket ssh.service`. Zapíš si prihlasovacie meno a pridelenú IP adresu servera. Tie zadáš na svojom NB/PC. Skontroluj Ubuntu 24.04, architektúru x86_64, adresu v dohodnutej sieti a aspoň jednu aktívnu jednotku SSH. Pri VM si odčítaj adresu z konzoly Ubuntu vo vnútri VM. Adresa, ktorou otváraš správu Proxmox, patrí hostiteľskému serveru. Ak OpenSSH pri inštalácii chýbal, použi `sudo apt-get update`, `sudo apt-get install openssh-server` a `sudo systemctl enable --now ssh.service`. Vypíš verejný odtlačok hostiteľa cez `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.
## Vytvor si vlastný kľúč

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

## Spáruj notebook so svojím Ubuntu

1. Ak verejný kľúč vlastníka nebol pridaný pri inštalácii, v konzole servera **pod osobným účtom vlastníka** spusti `mkdir -p -m 700 ~/.ssh`, potom `nano ~/.ssh/authorized_keys`. Pridaj celý verejný riadok zo súboru s príponou `.pub`, zachovaj pôvodné riadky, ulož cez Ctrl+O, Enter a ukonči Ctrl+X. Ak editor nano chýba, použi `sudo apt-get install nano`. Nastav `chmod 700 ~/.ssh` a `chmod 600 ~/.ssh/authorized_keys`.
2. Na NB/PC otvor terminál a skontroluj `ssh -V`. Ak Windows príkaz nepozná, v Nastaveniach vyhľadaj Voliteľné súčasti a pridaj **OpenSSH Client**. Otvor nové okno PowerShellu. Ak názov servera ešte nie je dostupný cez DNS, použi jeho IP. Spusti `ssh -o HostKeyAlgorithms=ssh-ed25519 jana@nexus` s vlastným účtom a adresou. Pri prvom spojení porovnaj odtlačok s údajom priamo z konzoly. Over `whoami` a `hostname`, potom `exit`. Pri prístupe cez SSH alias používaj ten istý alias aj pri kopírovaní a spúšťači. Pred dvojklikom na spúšťač zadaj na Windows v PowerShelli `ssh -o BatchMode=yes -o PreferredAuthentications=publickey -o StrictHostKeyChecking=yes jana@nexus whoami`. Musí sa vypísať tvoje meno bez výzvy na heslo servera. Pri chybe najprv odomkni SSH kľúč v osobnom správcovi a skontroluj používateľské meno, verejný kľúč aj adresu. Agent má vlastný autorizovaný prístup. [OpenSSH v Ubuntu](https://ubuntu.com/server/docs/how-to/security/openssh-server/)

## 3. Nainštaluj Nexus

Rozbaľ dôveryhodný archív aj na svojom NB/PC. Na serveri treba Python 3, ktorý štandardná inštalácia Ubuntu Server obsahuje, a prístup k podpísaným balíkom Ubuntu. Na NB/PC otvor terminál v priečinku, kde sa nachádza samotný ZIP. V súkromnom pracovnom priečinku na NB/PC pomenuj svoju kópiu ZIP-u `nexus-foundation.zip`. Nasledujúce príkazy spúšťaj po jednom. V každom z nich nahraď `jana@nexus` svojím menom a adresou servera. Skopíruj archív a otvor spojenie.

```text
scp nexus-foundation.zip jana@nexus:~/
ssh jana@nexus
```

Teraz už píšeš do konzoly Ubuntu na serveri. Zadaj nasledujúce príkazy. Pri `sudo` zadávaš heslo svojho účtu Ubuntu. Počas písania hesla obrazovka nezobrazuje znaky.

```sh
python3 -m zipfile -e ~/nexus-foundation.zip ~/nexus-prvy-start
cd ~/nexus-prvy-start
bash setup-ubuntu.sh --check
sudo bash setup-ubuntu.sh
```

Na čistej podporovanej inštalácii tento posledný príkaz zabezpečuje potrebné balíky, vyhradený účet služby, prístup vlastníka, inicializáciu registra MariaDB a službu systemd s automatickým štartom. MariaDB používa lokálny socket. Webová konzola počúva na slučkovej adrese servera. Po úspechu musí `systemctl is-active redimo-nexus` vrátiť `active`. Potom ukonči staré SSH spojenie cez `exit`; nové spojenie už použije nové členstvo vlastníka. Kontrolné súčty overujú obsah balíka. Distribučný podpis zostáva podmienkou verejného vydania.

### Pred vstupom z notebooku

Na Ubuntu zadaj `systemctl is-active mariadb redimo-nexus redimo-nexus-vault redimo-nexus-vector redimo-nexus-vector-gateway`. Očakávaj päť riadkov `active`. Ak niektorý chýba, poznač si názov služby a jej stav. Pri výpadku internetu môžeš po obnovení siete zopakovať pôvodný inštalačný príkaz z toho istého ZIP-u pod tým istým vlastníkom. Pri hlásení o inom vydaní alebo existujúcich údajoch sa vráť k overeniu cieľa a postupu zmeny.

Trezor začína zapečatený. Po odsúhlasení vstupu rozbaľ v prvom rozhovore **Trezor poverení**. Keď vidíš **Čaká na vlastníka**, vo Windows otvor z rozbaleného priečinka **Open-NexusVault.vbs**. Vlastník si u seba vytvorí obnovovací kľúč a jeho chránenú zálohu. Tieto kroky urob pred ukladaním prvých tajomstiev. Postup vrátane odomknutia po reštarte je v [návode k miestnemu trezoru](VAULT.md). Počiatočný vektorový index je prázdny.

Pri automatizovanom štarte z čistej serverovej konzoly môže správca použiť `bash setup-ubuntu.sh --owner MENO` pod účtom root. MENO nahradí existujúcim bežným používateľským účtom určeným vlastníkom. Príkaz na bežnej ručnej inštalácii zostáva `sudo bash setup-ubuntu.sh`.

## 4. Otvor Nexus na NB/PC

**Windows:** odomkni schválený SSH kľúč vo svojom správcovi kľúčov. V rozbalenom priečinku dvakrát klikni na **Open-Nexus.vbs**, zadaj používateľa a adresu mozgu (napríklad `jana@nexus`) a potvrď. Prehliadač najprv ukáže stav pripojenia. Ak podpisovací agent žiada potvrdenie, over kľúč a povoľ ho osobne. Pri chybe otvor odkaz na návod k párovaniu a po oprave použi možnosť skúsiť znova v okne spúšťača. Po overení sa konzola otvorí v samostatnej karte. Súkromné spojenie beží na pozadí. Pri hodinách, prípadne medzi skrytými ikonami, nájdeš **REDIMO Nexus**. Pravým tlačidlom otvor ponuku **Otvoriť konzolu** alebo **Odpojiť Nexus**. Pri dvojkliku sa port vyberie automaticky. Ak chceš pevný port v rozsahu 1024–65535, spusti napríklad `wscript.exe .\Open-Nexus.vbs jana@nexus 49160`. Rovnaký alias a port znovu otvoria príslušný tunel. Pre spravované párovanie môže správca pripraviť samostatný profil napríklad v `%LOCALAPPDATA%\REDIMO\Nexus\ssh-config\nexus.conf`. Pre `nexus` aj `jana@nexus` ho spúšťač odovzdá OpenSSH cez `-F`. Nastavenie pre ostatné SSH spojenia ostáva samostatné. Zavretie karty ponechá tunel dostupný pre ďalšie otvorenie.

**Ak karta Pripojenie oznámi, že server prijal verejný kľúč a podpis zlyhal**, notebook sa už dostal k správnemu účtu na serveri. Pri tímovom trezore oznám správcovi výsledok a verejný odtlačok kľúča. Správca overí, či Windows dokáže použiť ten istý kľúč na podpis. Keď podpis funguje, v okne spúšťača klikni na **Skúsiť znova**. Prehliadač otvorí súkromnú konzolu, v ktorej si môžeš prečítať a potvrdiť prvý súhlas.

Súčasťou serverovej inštalácie je lokálny Qdrant a viacjazyčný model na vyhľadávanie v schválenom textovom obsahu. Čistý index je prázdny. Overenie, príklady, oprávnenia a podporovaný rozsah uvádza [návod pre vektorovú databázu](VECTOR.md).

Ak chceš na tomto počítači vždy otvárať Nexus v Google Chrome, v PowerShelli raz spusti `[Environment]::SetEnvironmentVariable("REDIMO_NEXUS_BROWSER","chrome","User")`. Táto voľba platí iba pre spúšťač Nexusu. Na obnovenie predvoleného prehliadača Windows použi rovnaký príkaz s hodnotou `$null` namiesto `"chrome"`.

Nový spúšťač žiada ďalšie otvorenie konzoly cez pôvodné overené SSH spojenie. Po bežnom reštarte služby obnov otvorenú kartu. Pokiaľ jej platí pôvodná osemhodinová relácia a pôvodné SSH spojenie stále beží, môžeš pokračovať. Po výpadku siete spúšťač obnovuje tunel na rovnakom lokálnom porte. Ak potrebuje nový podpis, odomkni schválený kľúč vo svojom správcovi a klikni na **Skúsiť znova**. Pri explicitnom odpojení zanikne prístup kariet patriacich k tomuto spojeniu. Pri zastavení služby alebo vypnutí servera sa odstráni aj súkromná dočasná evidencia relácií.

Ak Windows Script Host alebo firemná politika spustenie obmedzuje, použi schválený spôsob spúšťania alebo Python variant. Diagnostický režim spustíš v PowerShelli príkazom `.\Open-Nexus.ps1 jana@nexus`. V tomto režime Enter ukončí spojenie.

**Linux, macOS alebo PC s Pythonom 3:** v rozbalenom priečinku spusti `python3 open-nexus.py jana@nexus` (vo Windows aj `py -3 open-nexus.py jana@nexus`).

Spúšťač vytvorí tunel, vyžiada krátkodobý jednorazový vstup a otvorí predvolený prehliadač. Prihlásenie do SSH vykoná vlastník. Pri použití Python variantu ponechaj terminál otvorený počas práce a spojenie ukonči klávesom Enter. Novým spustením sa dostaneš k tým istým dátam. Právo na vydanie vstupu má účet, ktorému správca udelil členstvo v skupine vlastníkov. Táto verzia identifikuje účet cez SSH. Samostatná evidencia a odvolanie konkrétnych NB/PC bude súčasťou plného párovania.

**Keď sa stránka neotvorí:** v konzole Ubuntu skontroluj `systemctl is-active redimo-nexus.service`. Potom spusti `curl -sS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18745/start`. Očakávaj `200` pre požiadavku **GET**. Konzola na **HEAD** (napr. `curl -I`) odpovedá `501`, čo samo osebe neznamená výpadok. Adresa 127.0.0.1 vždy označuje zariadenie, na ktorom príkaz beží. Na notebooku pri otvorenom tuneli použi port z adresného riadka prehliadača. V PowerShelli ho over takto:

```powershell
$nexusPort = [int](Read-Host 'Číslo lokálneho portu z adresného riadka')
curl.exe -sS -o NUL -w "%{http_code}\n" "http://127.0.0.1:$nexusPort/start"
```

Ak server vráti 200 a notebook sa nepripojí, skontroluj bežiaci spúšťač a zopakuj SSH prihlásenie pre ten istý alias. Ak aj notebook vráti 200, tunel sprístupnil verejnú príručku. Prístup vlastníka over otvorením konzoly cez spúšťač a vlastným rozhodnutím na obrazovke súhlasu. Pri žiadosti o pomoc stačí výsledok jednotlivých krokov a kód chyby. Úplnú adresu s lístkom, interné názvy a adresy zariadení či podrobnosti tímového trezoru nechaj v súkromnom prostredí.

V hlavičke otvor ponuku **SK** a zvoľ jazyk konzoly. Vedľa nej je prepínač vzhľadu. Názvy vlastných projektov, správy a odpovede agentov ostanú v jazyku autora. Prejdi myšou nad zvonček a pod ikonou sa otvorí náhľad upozornení. Kliknutím alebo klávesom Enter ho necháš otvorený. Zavri ho klávesom Esc, tlačidlom **Zavrieť upozornenia** alebo kliknutím mimo neho. V pôvodnom formulári môžeš hneď pokračovať s rovnakými hodnotami. Upozornenie **Jeden uzol** môžeš označiť ako prečítané. Jeho farba a aktívny stav ostanú, kým Nexus neoverí ďalší samostatný aktívny uzol.

Kliknutím na notu zapneš generovanú hudbu. Počas práce reaguje na kliknutia, pohyb, posúvanie, klávesnicu aj otvorenie inej agendy. Prehrávanie pokračuje aj na pozadí, pokiaľ prehliadač alebo zariadenie kartu neuspí. Hudbu môžeš vypnúť notou a znova spustiť nastavením hlasitosti nad nulu.

### Voliteľný dizajnový katalóg

Po inštalácii je **Dizajnový katalóg** vypnutý a prázdny. Vlastník ho môže zapnúť po otvorení konzoly. Potrebuje ZIP a nezávislé potvrdenie schválenej verzie a jej odtlačku SHA-256, napríklad od správcu vydania cez už overený kanál. Údaj uvedený iba v samotnom ZIP-e nestačí na overenie pôvodu.

1. Na notebooku porovnaj odtlačok celého ZIP-u so schválenou hodnotou. Vo Windows otvor v priečinku s archívom PowerShell a spusti `Get-FileHash -Algorithm SHA256 -LiteralPath .\katalog.zip` s vlastným názvom súboru. V Ubuntu použi `sha256sum katalog.zip`. Porovnaj všetkých 64 znakov. Ak sa líšia, import zastav.
2. V menu otvor **Dizajnový katalóg**, vyber ZIP, zadaj schválenú verziu a jej SHA-256 malými písmenami. Zaškrtni súhlas a stlač **Importovať a aktivovať**. Skontroluj zobrazenú verziu, počet položiek a názvy projektov.
3. Na návrat zvoľ predchádzajúcu uloženú verziu v časti **Zmeniť aktívnu verziu**. Ak katalóg nechceš používať, vyber **Vypnuté**. Potvrď voľbu a stlač **Použiť výber**. Uložené verzie zostanú v miestnej databáze.

### Nové vydania v upozorneniach

Na serveri kontroluje dostupnosť nového jadra časovač po štarte a každú noc. Otvor zvonček v hlavičke. V časti **Aktualizácie jadra** uvidíš výsledok kontroly. Pri novšom overenom vydaní sa zobrazí jeho číslo a upozornenie zostane aktívne až do potvrdenia inštalácie. Prečítanie upozornenia nemení verziu systému. O samotnej inštalácii rozhoduje vlastník cez bránu zmien.

Verejné vydanie dostane adresu HTTPS aj verejný overovací kľúč od vydavateľa už v inštalátore. Interný základ pred otvorením oficiálneho kanála zobrazí stav chýbajúceho zdroja. Pri výpadku siete alebo neplatnom podpise zostáva posledný overený výsledok uložený. Ak chce správca zopakovať kontrolu hneď, na Ubuntu spustí `sudo systemctl start redimo-nexus-update.service` a otvorí zvonček.

**Ak vydanie mení databázovú schému:** správca najprv overí podporovaný migračný postup pre konkrétnu východiskovú a cieľovú revíziu. `setup-ubuntu.sh` pri už nainštalovanej inej revízii skončí hlásením „Iné vydanie je už nainštalované.“ Záznam revízie ponechaj na mieste. Pred schválenou zmenou priprav konzistentný bod obnovy pre databázu, súbory a trezor v rovnakej verzii a over možnosť návratu. Ak nie je dostupný overený upgrade, na čistej skúšobnej VM možno skúsiť novú inštaláciu až po potvrdení vlastníka, že netreba preniesť žiadne reálne údaje. Pri opakovanej čistej skúške na tej istej VM môže správca ponechať pôvodný systémový disk odpojený ako bod návratu. Po overení nezávislej zálohy vytvorí samostatný zapisovateľný disk zo snímky čistého Ubuntu. VM riadne vypne, pripojí len nový systémový disk a overí poradie štartu. Po spustení skontroluje názov servera, jeho SSH odtlačok a znova pridá overenú verejnú časť kľúča notebooku, ak vznikla až po vytvorení snímky. Pred odovzdaním porovná vydanie podávané konzolou s overeným ZIP-om. Ak skúška zlyhá, zastav zápisy do novej inštancie, obnov overený pôvodný stav a pred pokračovaním skontroluj prihlásenie vlastníka a údaje.

## 5. Vyber manažérov, uzly a spôsob štartu

Po prvom otvorení si prečítaj upozornenie o možnej nevratnej strate dát. Ak súhlasíš s pokračovaním, potvrď ho osobne. Ak si ešte neoddelil dáta alebo neoveril zálohu, môžeš odísť a vrátiť sa po príprave. Potom v **Prvom rozhovore** otvor **Úvodné nastavenie**. Po návrate do konzoly sprievodca pokračuje pri najbližšom nepotvrdenom kroku.

1. **Manažéri L0+.** Vyber počet manažérov a pokračuj. Pre každého sa otvorí vlastný krok. Vyber poskytovateľa, skontroluj dostupnosť jeho oficiálnej aplikácie a zvoľ spôsob pripojenia. Účet môžeš pripojiť hneď alebo pripojenie odložiť. Potvrdením uložíš dané miesto v zostave. Po poslednom manažérovi nasledujú uzly. Odporúčaná zostava má tri miesta. Pri nedostatku hlasov sa úkon s predpísaným kvórom pozastaví. Pri nezhode o závažnej zmene rozhoduje CEO.
2. **Uzly mozgu.** Odporúčané sú tri nezávislé zariadenia. Jeden uzol stačí na štart, jeho výpadok však zastaví prácu. Pri dvoch uzloch bez nezávislého svedka treba pri nejasnom rozdelení siete zastaviť zápisy. Panel **Ako pripraviť ďalšie uzly** vysvetľuje prípravu. Zvolený počet sa uloží ako plán. Overený počet sa zmení až na základe dôkazu o stave uzlov. Automatické rozšírenie a prevzatie práce po výpadku sú vo vývoji.
3. **Spôsob štartu.** Vyber **Začať s novým projektom** alebo **Pripraviť migráciu**. Tým sa pôvodný rozhovor premenuje na **Koordinácia ekosystému**. CEO v ňom pokračuje so svojimi manažérmi L0+ a má k dispozícii celú doterajšiu históriu. Panel **Správa manažérov L0+** sa zbalí. Rozbaľ ho, keď potrebuješ pripojiť odložený účet alebo upraviť zostavu. Pri príprave migrácie si pred odoslaním skontroluj adresáta a znenie zadania.

### Diktovanie a prílohy v prvom rozhovore

**Pamäť pre voliteľné diktovanie.** Pred inštaláciou spusti v Ubuntu `free -h`. V riadku `Mem:` ukazuje stĺpec `total` pamäť, ktorú Ubuntu vidí, a `available` odhad pamäte dostupnej pre ďalšiu prácu. Pri jednej krátkej slovenskej nahrávke potreboval samotný prepisovací program na načítanie modelu až **1,67 GiB** a pri prepise až **2,13 GiB**. Je to príklad z jedného merania. Nechaj rezervu pre Ubuntu, databázu a ďalšie bežiace služby. Pri VM kontroluj hodnoty priamo v Ubuntu počas bežnej záťaže. Nastavené maximum VM môže byť vyššie než pamäť, ktorú má práve pridelenú. Ak rezerva nestačí, môžeš začať písaním a diktovanie doplniť po pridelení ďalšej pamäte.

Ak chceš aj miestny slovenský prepis na serveri, pri prvej inštalácii použi `sudo bash setup-ubuntu.sh --with-dictation`. Po inštalácii ho môžeš doplniť cez `sudo bash /opt/redimo-nexus/current/install-dictation.sh --enable`. Tým povolíš stiahnutie asi 2 GB pre lokálny model a jeho knižnice. Na rozpoznávanie Nexus používa lokálny faster-whisper a overenú konverziu modelu Whisper. Nahrávka sa spracuje v pamäti. V prehliadači klikni na mikrofón, povoľ ho pre danú stránku a nadiktuj najviac 30 sekúnd. Prepis môžeš upraviť pred odoslaním.

Sponkou pripojíš najviac tri neprázdne súbory ľubovoľného formátu, spolu do 1 MiB. Pri chýbajúcej čítačke preskúmaj požiadavku v rozhovore. Pri známom balíku uvidíš konkrétnu verziu a zdroj. Po schválení môže správca prevziať plán zmeny, vykonať ho cez bránu a tlačidlom **Overiť znovu** otestovať pôvodnú prílohu. Pri neznámom formáte môžeš samostatne povoliť zistenie vhodnej čítačky.

Pri koncepte pre konkrétneho agenta sa zobrazí stav doručenia. Pre prvú živú úlohu je v tomto vydaní pripravené všeobecné zadanie migračného plánu. Na odovzdanie súkromného textu a obsahu príloh externému poskytovateľovi potrebuje inštalácia schválené pravidlá ochrany údajov a projektové oprávnenie na export.

Pri inštalácii diktovania bez internetu má správca vopred pripraviť `python3-venv` so závislosťami pre Ubuntu 24.04, `libseccomp2`, adresár s overenými balíkmi Python a adresár modelu. Použije `sudo bash /opt/redimo-nexus/current/install-dictation.sh --enable --offline /cesta/wheels /cesta/model`. Inštalátor porovná bajty s odtlačkami v balíku Nexus a overí spustenie modelu pod účtom služby.

### Kto môže prevziať úlohu

V pracovnom priestore otvor **Agenti**. Pri manažérovi alebo pracovníkovi si pozri stav, čas posledného overenia a limity pripojeného účtu. Hodnota **0 % využitia** má zmysel iba s platným meraním. Ak údaj chýba, Nexus zobrazí **Bez údaja**. Pri rôznych časových oknách môže mať účet kapacitu na nasledujúcich päť hodín a súčasne vyčerpaný týždenný limit.

Pred zadaním práce skontroluj aj príslušnosť k rozhovoru. Pri chýbajúcom overení nechaj úlohu čakať, prípadne zvoľ iného oprávneného pracovníka so známou kapacitou. Pri zadaní viacerým manažérom zachovaj požadovaný počet rozhodnutí. Text si môžeš uložiť do miestneho rozhovoru aj počas výpadku. Skutočné prevzatie práce potvrdzuje až odpoveď alebo potvrdenie konkrétneho agenta.

### Účet poskytovateľa

Na stránke manažéra vyber poskytovateľa a spôsob pripojenia. Ak na uzle chýba podporovaná aplikácia, použi **Nainštalovať oficiálnu aplikáciu**. Príprava prebehne na serveri a stav sa obnoví v tej istej karte. Server potrebuje odchádzajúce HTTPS spojenie na stiahnutie aplikácie a na spojenie s poskytovateľom.

| Zvolený prístup | Čo urobíš na notebooku |
|---|---|
| Účet alebo predplatné s kódom zariadenia | Otvor odkaz z Nexusu, skontroluj účet a jednorazový kód a potvrď ho u poskytovateľa. Po návrate do Nexusu skontroluj výsledok. Pri Meta sa samostatne overí aj nárok na predplatné. |
| API kľúč | Otvor konzolu poskytovateľa. Vyber fakturačný účet, vlož kľúč a zadaj ID modelu dostupného v tomto účte. Po potvrdení môže krátka skúška spotrebovať kredit. Po reštarte služby treba API účet znovu pripojiť. |
| Členský kľúč Kimi | Vyber metódu pre členstvo Kimi Code. Pred potvrdením skontroluj členský plán. Samostatnú fakturáciu Moonshot Open Platform vyber iba pri použití jeho API kľúča. |
| Osobné predplatné Claude | Sprievodca uvedie postup priameho prihlásenia do nezmenenej aplikácie Claude Code. Na automatické vypracovanie zadania v Nexuse slúži vlastný kľúč Claude Console. |
| Cerebras – oficiálne SDK | Použi **Nainštalovať oficiálne SDK Cerebras**, potom zadaj svoj kľúč a model Cerebras. Jedno potvrdenie povoľuje overenie modelu. Plán odošleš osobitne. |
| Priame použitie u poskytovateľa | Sprievodca zobrazí oficiálny návod a stav podpory úloh v Nexuse. Ak konkrétny spôsob nespracuje zadanie z pracovného priestoru, môžeš účet odložiť alebo zvoliť iného manažéra. |

Ak tvoj poskytovateľ chýba, pri výbere manažéra otvor **Chýba poskytovateľ?**. Zadaj názov a podľa potreby HTTPS adresu oficiálnej dokumentácie. Uložený návrh sa zobrazí ako **Nepripojený · čaká na overenie konektora**. Kľúč do návrhu nepatrí.

1. Pri pripojení skontroluj názov aplikácie, svoj účet, fakturáciu a zvolený model. Overenie účtu a odoslanie plánu sú dva samostatné kroky.
2. Ak si zvolil migráciu, v prehľade klikni na **Prejsť k zadaniu migrácie**. Pri pripravenom účte si prečítaj celý text. Ak si účet pripojil až v tomto kroku, použi **Zobraziť prvé zadanie**. Klikni na **Odoslať zobrazené zadanie agentovi**. Poskytovateľ dostane iba tento všeobecný text. Správy CEO, prístupové údaje a obsah zdrojových systémov zostávajú mimo zadania.
3. Sleduj **Hlavný cieľ**. Po doručení odpovede si plán prečítaj v časti **Rozhovor CEO** vpravo. Históriu môžeš posúvať pri stále dostupnom poli na správu. Na telefóne ťa k nemu presunie **Prejsť na rozhovor**. Ak agent na konci výslovne položí otázku vlastníkovi, nájdeš ju aj pri cieli. Pri potrebe ďalšieho názoru vyber iného poskytovateľa. Pokus a odpoveď zostávajú v MariaDB po zatvorení notebooku. Stav **Výsledok nepotvrdený** môže znamenať aj prerušenie po prijatí požiadavky poskytovateľom. Opätovné odoslanie sa vykoná až po tvojom kliknutí a môže opätovne spotrebovať kredit.
4. Odpojenie ukončí miestny prístup Nexus. Úplné odvolanie oprávnenia vykonáva vlastník aj u poskytovateľa. Stav pripojenia poskytovateľa po reštarte over priamo v prvom rozhovore. Prístup do konzoly a platnosť prihlásenia u poskytovateľa sa overujú samostatne. Pred ostrým prevzatím treba pre každú agendu overiť zdrojové oprávnenia, mapovanie, skúšobný import, obnovu a samostatne schváliť prechod zápisov.

V prvom rozhovore môžeš otvoriť príručku manažéra aj pri založení nového projektu. Prečítanie príručky neodošle zadanie. Pri migrácii zobrazí náhľad celú verejnú príručku aj presnú otázku pre poskytovateľa. Až potvrdením náhľadu povolíš toto odoslanie. Po aktualizácii, ktorá zmení zadanie, otvor náhľad znova. Pôvodný text už uložených pokusov zostáva v rozhovore.

## 6. Over výsledok a odovzdaj ho

Cieľ sa odvodzuje zo skutočne prideleného zadania. Cez **Upraviť cieľ** môžeš uložiť smerovanie vlastníka. Pri rozpracovanej úlohe zostane viditeľné, na čom už agent pracuje. **Použiť cieľ zo zadania** obnoví automatické zobrazenie.

Nad poľom **Správa** otvor výber **Adresát**. Zaškrtni jedného alebo viacerých pripojených účastníkov tohto vlákna. Ak chceš osloviť dvoch z troch manažérov, zaškrtni ich dve mená. Voľba **Tento rozhovor** uloží správu do vlákna bez menovitého adresáta. Keď sa vybraný manažér medzitým odpojí, rozpracovaný text aj prílohy zostanú vo formulári a výber môžeš upraviť. Pri uloženej menovitej správe uvidíš adresátov. Prevzatie úlohy poskytovateľom sa overuje samostatne.

Vo vlákne **Koordinácia ekosystému** napíš krátku správu a klikni na **Odoslať správu**. Tým sa pridá do lokálnej histórie. Otvor **Projekty**, vytvor **Moja prvá skúška**, do jeho vlákna napíš druhú správu. Zavri spojenie a otvor ho znova. Prvá správa musí byť v koordinačnom vlákne, druhá v príslušnom projekte. Po dohodnutom reštarte skúšobného servera over aj automatický štart, nové prihlásenie a obidve správy. Agent zapíše výsledok každej skúšky, overenú verziu a spôsob obnovy. Táto skúška overuje vlastnícku konzolu. Plné prevzatie ekosystému bude navyše vyžadovať živých L0+, prvé zadanie migrácie, prevzatie agend, obnovu a skúšky profilov 1/2/3 podľa ARCHITEKTURA.md.

| Ak vidíš | Ako pokračovať |
|---|---|
| SSH nepozná server alebo sa zmenil odtlačok | Porovnaj adresu a odtlačok cez konzolu správneho stroja. Po zmene servera nech jeho identitu potvrdí vlastník. |
| Existujúca schéma alebo kolízia systémového účtu | Zastav inicializáciu, zisti vlastníka existujúcich údajov a vyber čistú inštanciu alebo plán riadenej migrácie. |
| Účet nemôže získať jednorazový vstup | Prihlás sa novým SSH spojením. Over `id`, členstvo v `nexus-owners` a stav služby. |
| Databáza dočasne nedostupná | Správca overí `systemctl status mariadb redimo-nexus`. Po obnovení DB zopakuj pôvodnú požiadavku. |
| Poskytovateľ odmieta prístup | Skontroluj zvolený účet, oprávnenia, model, región a kredit. Ak prihlásenie cez ChatGPT zlyhá alebo kód vyprší, zvoľ znova **Prihlásiť cez ChatGPT** a na stránke OpenAI potvrď nový kód. |


### Pravidlá a návody v prvom rozhovore

Otvor **Ako spravovať ekosystém**. Vyber tému podľa úlohy. Pri každej nájdeš stav funkcie a revíziu návodu z miestnej DB. Pravidlá zahŕňajú kvórum, schvaľovanie obnovy, evidenciu limitov a prijatie modelového projektu. Potvrdené znenie zadania pre poskytovateľa sa zobrazuje samostatne.
