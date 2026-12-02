# Skúška replikácie databázy Nexusu

Na samostatnom skúšobnom Ubuntu 24.04 x86-64 priprav z distribúcie Ubuntu balíky MariaDB Server, MariaDB Client, galera-4, rsync a nástroje iproute2 a util-linux. Zo zdrojového priečinka vydania spusti:

```sh
sudo python3 -B tools/test_galera_quorum.py
```

Skúška vytvorí vlastné menné priestory procesov, siete a pripojených súborových systémov. V sieti má iba loopback. Tri nové procesy MariaDB používajú vlastné dočasné adresáre, sokety a schému dodanú inštalátorom. Pri rozbalených distribučných balíkoch možno nastaviť `B` na prefix so spustiteľnými súbormi MariaDB a `GALERA_PROVIDER` na cestu ku knižnici Galery. Skúška skončí ukončením vlastných procesov a odstránením pracovných dát.

| Scenár | Výsledok na MariaDB 10.11.14 a Galere 4.16 |
|---|---|
| Tri živé uzly | Všetky tri ohlásili stav Primary/Synced. Inštalátor vytvoril 58 tabuliek Nexusu s InnoDB a primárnym kľúčom. Lokálna rola aplikácie dokázala čítať na každom uzle. |
| Náhly výpadok tretieho procesu | Dvojica sa ustálila za 6,173 s. Zápis správy s prílohou na jednom zdravom uzle a čítanie s čakaním na aplikovanie zápisov na druhom trvali spolu 0,031 s. Overili sa identifikátory aj odtlačky obsahu. |
| Návrat tretieho uzla | Obnovený proces dobehol a prečítal zápis vzniknutý počas výpadku za 6,932 s. V tomto behu jeho denník zaznamenal SST aj IST. |
| Súbeh rovnakého request_id | Opakovanie rovnakej správy cez procedúru vlastníka zanechalo jednu správu a jednu prílohu. Pri dvoch úmyselne prekrytých transakciách s rovnakým unikátnym ID prešiel jeden commit. Druhá transakcia dostala 1213. Opakovanie cez procedúru s rovnakým ID zanechalo jediný riadok. Konfliktný obsah pod už použitým ID databáza odmietla. |
| Dva uzly bez svedka | Po riadnom odchode tretieho uzla mala skupina dvoch hlasujúcich členov. Náhle ukončenie jedného ponechalo druhý v stave non-Primary; po 5,770 s odmietol zápis chybou 1047. |
| Zámok poskytovateľa | Dve spojenia na dvoch uzloch naraz úspešne získali rovnaký pomenovaný zámok GET_LOCK. Súčasný zámok použitý procedúrou aplikácie `provider_lock` koordinuje iba práce na jednej inštancii MariaDB. |

Časy sú meraním jedného lokálneho behu. Voľba počtu uzlov vo webovom sprievodcovi eviduje plán. Táto skúška zapína Galeru výlučne vo svojom dočasnom prostredí. Aplikácia v distribúcii používa lokálny soket. Pred podporou prevádzkového profilu treba overiť výber zdravého zapisujúceho uzla a jediného vykonávateľa externých úkonov s ochranou pred dvojitým vykonaním, obnovu po strate väčšiny, chránený prenos medzi zariadeniami, samostatné identity a dostupnosť trezoru, súborov a indexu. Potvrdená replikácia správy nedokazuje prevzatie úlohy poskytovateľom. Obnovu staršieho stavu dokladá [samostatná skúška obnovy databázy](SINGLE-NODE-UPGRADE.sk.md).

Pravidlá kvóra, obmedzenia pomenovaných zámkov a podmienky pre InnoDB popisuje výrobca. [Kvórum Galery](https://mariadb.com/docs/galera-cluster/high-availability/understanding-quorum-monitoring-and-recovery), [obmedzenia MariaDB Galera Cluster](https://mariadb.com/docs/galera-cluster/reference/mariadb-galera-cluster-known-limitations)
