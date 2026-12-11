# Miestna brána pre GrokBot

Bežná inštalácia Ubuntu 24.04 x86-64 pripraví izolované prostredie Python 3.12 a obe služby z vydania. Vlastníkom konfigurácie je správca tejto inštancie. Most počúva na slučke 127.0.0.1 na porte 8770 a komunikuje s lokálnou MariaDB cez Unix socket. Brána používa port 8766 na slučke. Sprístupniť sa smie iba HTTPS vstup brány. Most, riadiaci socket aj databáza ostávajú miestne.

## Pred prvým pripojením

Ak chýba verejná adresa, inštalátor dodá obe služby a spustí most. Konzola umožní párovanie po príprave vlastného HTTPS vstupu. Správca nasmeruje doménu tejto inštancie s platným certifikátom cez svoju reverznú proxy na 127.0.0.1:8766. Proxy zachová verejnú hlavičku Host. V existujúcom súbore `/etc/redimo-nexus-brana-boti/brana.env` nastaví `NEXUS_BRANA_URL` na tento pôvod HTTPS bez cesty. Ostatné nastavenia ponechá. Potom zopakuje podporovanú prípravu v aktívnom vydaní.

```sh
sudo bash /opt/redimo-nexus/current/provider-preparation.sh prepare
```

Stav `customer_https_origin_required` označuje tento krok. Stav `local_gateway_active` znamená, že miestne služby bežia. Dostupnosť verejného certifikátu a smerovania overí správca. Používateľ potom pridá svojho bota v konzole a vykoná párovanie v prihlásenom prehliadači. Príprava nevytvára botov, nepristupuje k osobnému účtu a nespúšťa platené volanie.

Inštancia, ktorá chce len botov „Grok v Nexuse“ (typ `grok-nexus`), môže bránu spustiť aj bez verejnej adresy: vlastník doplní do `brana.env` riadok `NEXUS_BRANA_BEZ_ADRESY=1` a zopakuje prípravu. Stav je potom `local_gateway_internal`. Brána nemá verejný vstup a boti zvonku dostanú `no_public_address`. Príprava zároveň vždy vytvorí systémový účet `nexus-grok-nexus` a zapne jednotku `redimo-nexus-grok-nexus.service`. Spúšťač sa rozbehne, keď existuje `/etc/redimo-nexus/bridge-launcher.json` s držiteľom Groka.

## Aktualizácia

Po podporovanom prepnutí na nové vydanie sa použije rovnaký príkaz prípravy. Režim `check` iba číta stav. Inštalátor nemení konfiguráciu, vlastníctvo existujúcich súborov, tabuľky pripojení ani osobné profily. Opakovaná príprava rovnakého vydania so správnymi jednotkami nereštartuje bežiace služby. Pri zmene prijatých jednotiek môže v schválenom okne krátko reštartovať most a bránu. Zachová existujúce väzby. Pri obsadenom porte, vlastnej upravenej jednotke alebo inom úložisku treba najprv vyriešiť konflikt so správcom. Zmenu už použitej verejnej adresy treba riešiť osobitne, keďže je súčasťou identity spojenia.

Brána nainštalovaná pred týmto vydaním (napríklad ručne do `/opt/redimo-nexus-brana-boti`) beží ďalej bez zmeny a príprava skončí stavom `manual_gateway_kept`. Prevod na bránu vydania je samostatný krok správcu: po kontrole vytvorí súbor `/etc/redimo-nexus-brana-boti/grokbot-prevod-povoleny` a zopakuje prípravu. Pôvodný adresár a údaje ostávajú na mieste.

## Návrat na predchádzajúcu verziu

Každá verzia brány má vlastný adresár `/opt/nexus-grokbot/<verzia>` vlastnený rootom. Príprava nový adresár len pridá a starší nemaže. Konfigurácia `/etc/redimo-nexus-brana-boti/brana.env` a údaje vo `/var/lib/redimo-nexus-brana-boti` a `/var/lib/redimo-nexus-most` sú spoločné pre všetky verzie a návrat ich nemení. Pri podporovanom návrate Nexusu na predchádzajúce vydanie bežia služby ďalej z adresára, na ktorý ukazujú ich jednotky. Ak treba bránu vrátiť na staršiu verziu, správca v schválenom okne obnoví jednotky `redimo-nexus-most.service` a `redimo-nexus-brana-boti.service` zo súborov `grokbot-most.unit` a `grokbot-gateway.unit` toho vydania. Tie ukazujú na jeho adresár. Potom spustí `systemctl daemon-reload` a reštartuje obe služby. Sonda hlási stav overený len vtedy, keď jednotky aj súbory zodpovedajú odtlačkom aktívneho vydania a procesy štartovali až po ich zápise.

Python knižnice sú dodané v pripnutom balíku s odtlačkami. Príprava neinštaluje balíky do systémového Pythonu. Adresáre údajov sú `/var/lib/redimo-nexus-brana-boti` a `/var/lib/redimo-nexus-most`. Služby používajú miestny účet s unixovou autentifikáciou. Konzola získava prístup len k riadiacemu socketu. Správca nepotrebuje preberať cudziu databázu, trezor, účet, tunel ani identitu.
