# Git a GitHub v projektovom paneli

V pravom páse portálu otvor **Repozitár**. Na výber sú dve pracovné plochy. V **Lokálnom Gite** sleduješ a ukladáš zmeny na serveri Nexusu. Na ploche **GitHub** spravuješ prepojenie, synchronizáciu a publikovanie. Vyber projekt podľa názvu. Ak patrí aktuálny rozhovor presne jednému projektu, panel ho otvorí. Päta panela uvádza inštalované vydanie portálu a odkaz na jeho zdrojový archív. Každý projekt má vlastnú pracovnú kópiu a samostatnú históriu.

V hornom riadku vidíš zvolený projekt, aktívnu lokálnu vetvu a krátky odtlačok posledného commitu. Kliknutím na vetvu alebo odtlačok otvoríš **Lokálny Git → Vetvy** aj z plochy GitHub. **Mimo vetvy** (odpojený HEAD) znamená, že je vybraný konkrétny commit mimo pomenovanej vetvy. Pred prvým commitom sa zobrazí aj tento stav.

**+** a **−** udávajú počty pridaných a odstránených textových riadkov v sledovaných súboroch oproti poslednému commitu, pred prvým commitom oproti prázdnemu stromu. Zmeny pripravené na commit a ďalšie úpravy tých istých riadkov sa započítajú raz. Nový súbor sa započíta po príprave na commit. Podmoduly sa do súčtu nezahŕňajú. Pri binárnych zmenách alebo nedostupnom úplnom súčte panel čísla neuvádza.

## Prvý commit a história

1. V zvolenom projekte vytvor lokálny repozitár. Nový repozitár je prázdny.
2. Na karte **Zmeny** vyber súbor zo zariadenia a skontroluj cieľovú cestu. Jedno nahratie môže mať najviac 512 KiB. Pri nahradení existujúceho sledovaného súboru si výslovne vyber jeho aktualizáciu.
3. Otvor rozdiel, priprav požadované súbory na commit, napíš správu a vytvor commit. Príprava ani commit neodosielajú obsah na GitHub. Panel pracuje s pracovnou kópiou na serveri inštalácie.
4. V **Histórii** vyber commit a prezri si zmenené súbory a rozdiel. V **Vetvách** môžeš vytvoriť vetvu a prepnúť sa na ňu, keď máš čistú pracovnú kópiu.

Prehľad vracia najviac 50 posledných commitov na aktívnej vetve, 200 položiek na zoznam a 64 KiB na náhľad rozdielu. Úplná história zostáva v Gite. Zmena vetvy, prípravy alebo súboru v druhej karte môže spôsobiť konflikt. Obnov údaje a skontroluj výber pred ďalším pokusom.

Na odovzdanie existujúcej schvaľovacej bráne otvor **Vetvy → Stiahnuť Git bundle**. Skontroluj názov vetvy a SHA a potvrď uloženie do svojho zariadenia. Bundle obsahuje commitnutú históriu tejto vetvy vrátane údajov autorov a starších, aj vymazaných verzií súborov. Pri zdieľaní patria do kontroly aj staršie citlivé údaje. Súbory bez commitu zostanú na serveri. Limit exportu je 16 MiB. Portál overí odtlačok a referenciu pred stiahnutím.

Prijímateľ overí veľkosť, dohodnutý odtlačok a `git bundle verify`, porovná jedinú očakávanú referenciu z `git bundle list-heads` s odovzdaným commitom a súlad objektov v izolovanej kópii cez `git fsck --strict`. Pri prijatí porovná nadväznosť na vlastný základ a preverí celý prijímaný rozsah podľa pravidiel projektu. Uloženie balíka do zariadenia nič nevkladá do brány ani na GitHub.

## Prepojenie s GitHubom

Na ploche **GitHub** zadaj organizáciu a repozitár, napríklad `Redimo-sk/redimo-nexus`. Po pripojení skontroluj vetvu a stav prístupu. Zobrazené údaje majú čas posledného obnovenia. Verejné repozitáre možno čítať bez účtu. Ak začínaš existujúcim projektom z GitHubu, pripoj ho k prázdnemu repozitáru **pred prvým lokálnym commitom** a stiahni jeho zmeny.

- Stiahnutie referencií aktualizuje znalosť vzdialenej vetvy. Aktualizácia pracovnej kópie vyžaduje čistú vetvu a posun vpred bez zlúčenia dvoch odlišných histórií.
- Na publikovanie musí inštalácia povoliť konkrétny projekt, repozitár a úkon. Commit najskôr pošli existujúcim postupom projektu do serverovej brány na prijatie. Po prijatí rovnakého commitu na rovnomennej vetve môže panel zrkadliť presne tento stav na GitHub. Portál nevykonáva vynútený push. Podpisovanie releasov ani schvaľovanie brány sa nemení.
- Koncept pull requestu vyžaduje povolenie a zhodu hlavy vzdialenej vetvy s vybraným commitom. Po strate spojenia obnov zoznam PR a over výsledok pred opakovaním.
- Pri výpadku siete zostáva lokálna história dostupná. Ak bol vzdialený zápis prerušený, úspech over na GitHube.

Pri prenose objektov platí limit 16 MiB na pack. Pre verejné repozitáre väčšie ako 256 MiB podľa GitHubu zostane dostupný prehľad a zoznam pull requestov. Veľké repozitáre používajú existujúci serverový proces projektu.

## Inštalácia a aktualizácia

1. V zdrojovom repozitári vytvor reprodukovateľný balík z presného revidovaného commitu. Príkaz `python3 tools/build_foundation.py vydanie.zip --revision COMMIT --provenance-out vydanie.json` vytvorí aj väzbu commitu na manifest. Túto väzbu musí vykonávateľ porovnať s prijatým commitom a manifestom. Samotný JSON nemá digitálny podpis.
2. Na čistej Ubuntu zavolá `setup-ubuntu.sh` inštalátor automaticky. V tomto bode už `current` ukazuje na nové vydanie. Voliteľný overený JSON k vydaniu možno doplniť opätovným spustením `bash install-project-repository.sh /cesta/k/vydanie.json`. Bez neho portál pozná odtlačok manifestu, no nepotvrdzuje Git commit.
3. Pred aktualizáciou ukonči nové spojenia a nechaj dobehnúť pracovníkov GitHubu. Over zálohu databázy a pracovných kópií projektov. Zaznamenaj HEAD a odtlačok rozpracovaného súboru v skúšobnom projekte.
   - Spusti `plan` aj `apply` pomocou `nexus_upgrade.py` z nového overeného balíka. Zadaj `--archive vydanie.zip`, `--approve-manifest SHA256_MANIFESTU` a pri zmene jednotiek panela `--project-repository-proof /cesta/k/vydanie.json`. Pre `apply` triedy 3 pridaj `--fenced`. Ak sa menia aj iné systémové súbory, ich inštaláciu a zhodu preukáž pôvodným postupom `--system-installed`.
   - Pred týmto krokom ponechaj pôvodné tri jednotky bez zmeny. Operátor zapíše ich stav, zastaví socket a zavolá existujúci inštalátor s `--prepare`. Po prepnutí `current` na nové vydanie zavolá `--activate`.
   - Na výslovný návrat použi rovnaký operátor s `rollback --approve-manifest PÔVODNÝ_MANIFEST --restore-backup`. Pri prerušení použi `recover --approve-manifest PÔVODNÝ_MANIFEST`. Zápisy do databázy po zálohe sa po obnove uchovajú v odloženej dátovej zložke. Over pôvodné jednotky, stav socketu a funkčnosť predchádzajúceho vydania. V skúšobnom projekte porovnaj HEAD a rozpracované súbory. Staršie potvrdenky bez uloženého stavu jednotiek vyžadujú samostatnú overenú obnovu.
4. Bez osobnej relácie over verejný archív a odtlačok nového JavaScriptu. Potom použi vyhradenú inštaláciu alebo pridelený skúšobný projekt s identitou oprávnenou spravovať projektový Git. Bežný účet pre izolovanú skúšku chatu nemá prístup k repozitárom vlastníka.

## Prístup k súkromnému repozitáru a zrkadlu

Správca uloží do `/etc/redimo-nexus/github-projects/<projekt-id>.json` konfiguráciu vlastnenú rootom. Príklad nižšie obsahuje iba vzorové netajné údaje. Nahraď ich schválenou identitou a čítacím umiestnením svojho projektu.

```json
{
  "repository": "example/project",
  "repository_id": 123,
  "permissions": ["read", "fetch", "publish", "draft_pr"],
  "central_lease_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
  "approved_mirror": "/srv/git/accepted/project.git"
}
```

Povoľ len potrebné úkony. Schválené zrkadlo musí byť samostatný lokálny bare repozitár pod správou serverovej brány. Vetvy `refs/heads/<vetva>` v ňom smie meniť iba táto brána. Pracovné účty portálu, používateľ a služba `nxv-github` doň nesmú zapisovať. Nepripájaj bežný klon ani nepreverený Git remote ako zdroj schválených commitov.

Na inštalácii s centrálnym trezorom oprávnený vydavateľ materializuje krátkodobé projektové poverenie cez `/run/redimo-nexus-github-credentials/<central_lease_id>` na tmpfs. Súbor patrí účtu `nxv-github`, má režim 0600, platnosť najviac 900 sekúnd a viaže projekt a číselné ID repozitára. Kontrakt je v `github_worker.py`. Token nesmie byť v projektovej konfigurácii, logoch, príkaze ani prehliadači. V samostatnej inštalácii s natívnym trezorom môže správca namiesto `central_lease_id` použiť `vault_ref` viazanú na `nxv-github/github/installation`. Obe cesty používajú GitHub App installation token obmedzený na jediný repozitár. Pri zrušení oprávnenia odober konfiguráciu, zneplatni poverenie u vydavateľa a obnov stav v paneli.

Pre prácu so súkromným repozitárom bez pull requestov povoľ projektu `read` a `fetch`. Ak smie publikovať schválené commity, pridaj `publish` a nastav `approved_mirror`. Na strane GitHub App pre tento profil stačí čítanie metadát a čítanie obsahu, pri publikovaní je potrebný aj zápis obsahu. Panel pri tomto nastavení nečíta zoznam pull requestov ani nevytvára koncepty. Webhook netreba.

Ak má používateľ čítať aj súkromné pull requesty, pridaj v projekte `list_pr` a v GitHub App povoľ čítanie pull requestov. Na vytváranie konceptov povoľ projektu `draft_pr` a aplikácii zápis pull requestov. Profil s `draft_pr` už zahŕňa načítanie zoznamu.

Pred prvým zápisom over cieľový repozitár, vetvu a SHA prijatý serverovou bránou. Po publikovaní porovnaj plný SHA na GitHube. Ak si vytváral povolený koncept, over na GitHube aj jeho číslo, stav a zdrojový commit.
