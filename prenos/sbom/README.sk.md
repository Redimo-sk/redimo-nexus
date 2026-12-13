# CycloneDX SBOM pre vydanie REDIMO Nexus

`gen_sbom.py` vytvorí bez prístupu na sieť CycloneDX 1.5 JSON z rozbaleného
stromu vydania. Používa iba štandardnú knižnicu Pythonu 3.

## Spustenie

Z koreňa rozbaleného vydania:

```powershell
python prenos\sbom\gen_sbom.py . --commit (git rev-parse HEAD) -o prenos\sbom\sbom.json
```

Na Linuxe je príkaz rovnaký s lomkami `/`:

```sh
python3 prenos/sbom/gen_sbom.py . --commit "$(git rev-parse HEAD)" -o prenos/sbom/sbom.json
```

Prvý pozičný argument musí označovať adresár, v ktorom je `foundation/` a
buď `SHA256SUMS`, alebo `foundation/SHA256SUMS`. Ak sú prítomné oba súbory,
prednosť má koreňový `SHA256SUMS`. Bez `-o` ide JSON na štandardný výstup.
`--commit` je nepovinný a prijíma 7 až 64 hexadecimálnych znakov.

Skript štandardne prepočíta SHA-256 každého inventarizovaného súboru a pri
chýbajúcom súbore alebo nesúlade skončí s návratovým kódom 2. Prepínač
`--no-verify-files` je určený iba na diagnostiku; v metadátach potom ostane
`redimo:inventory-files-verified=false`.

## Čo presne zbiera

1. **Súbory vydania.** Každý riadok `SHA256SUMS` sa stane komponentom typu
   `file` s uvedeným SHA-256. Licencia sa číta iba z
   `SPDX-License-Identifier` v prvých 80 riadkoch (najviac 32 KiB) daného
   súboru. Bez takej hlavičky sa zapíše `NOASSERTION`; všeobecná licencia
   projektu sa na súbor automaticky neprenáša.
2. **Pribalené závislosti.** Spracujú sa inventarizované JSON locky
   (`package-lock` vrátane balíkov xterm, zoznamy wheels/artefaktov,
   `redimo-studio.lock.json`, produktové balíky) a textové locky vo formáte
   `názov==verzia --hash=sha256:…`. NPM licencia sa preberá z poľa `license`.
   Ak ju lock neuvádza, výsledok je `NOASSERTION`. Samostatne sa pridajú
   komponenty doložené `THEME-NOTICES.txt`: Instrument Sans, Versilian
   Community Sample Library a vzorky Splendid Grand Piano (licenciu vzoriek
   klavíra určuje tabuľka overených licencií nižšie).
3. **Inštalované alebo sťahované balíky.** V súboroch vydania s názvom
   `setup*`, `install*`, `instalovat*` alebo `*installer*` sa rozpoznajú
   literalné balíky `apt install`, balíky z jednoduchých shellových polí,
   pripnuté pip locky, NPM lock použitý cez `npm ci`, pripnuté verzie a
   statické HTTPS adresy priamych artefaktov. Ku komponentu sa pridá
   `redimo:source=cesta:riadok` a `redimo:package-manager`. Dynamicky
   zostavený názov, ktorý sa nedá určiť zo statického textu, sa nehádže.
4. **Kontajnerové obrazy.** Zahrnú sa len literalné obrazy `docker`/`podman`
   nájdené v inventarizovaných skúšobných skriptoch. Majú typ `container`,
   `redimo:usage=test` a `redimo:container-scope=len skúšky`. Ak taký obraz
   vo vydaní nie je, komponent typu `container` sa nevytvorí.
5. **Klient, ktorý si adaptér sťahuje sám.** Meta „muse“ z `meta_native.py`
   sa zapíše s pripnutou verziou, veľkosťou, SHA-256 a adresou stiahnutia
   (`redimo:download-url`). Licencia ostáva `NOASSERTION` s poznámkou, že ho
   sťahuje server používateľa a platia podmienky Meta.

Inštalátor, ktorý si verziu berie z adaptéra (`--pin` a `read -r version`),
dostane hodnotu konštanty `VERSION` z adaptéra. Verzia, ktorú sa offline
nepodarí určiť, sa ako verzia nezapíše. Komponent dostane
`redimo:version-unresolved` s pôvodným textom. Názov skriptu a názov
stiahnutého produktu sa zlúčia do jedného komponentu (`gemini-cli`,
`groq-code-cli`, `kimi-code`, `qwen-code`).

### Overené licencie (posudok Právnika 2001182)

Tabuľka `VERIFIED_LICENCES` obsahuje licencie, ktoré Právnik prečítal
13. 12. 2026 z primárnych zdrojov. Patria sem klienti Gemini CLI, Qwen Code,
Kimi Code, Groq Code CLI a groq-mcp-server, modely Whisper turbo a MiniLM,
Grok CLI, Antigravity, Meta muse a vzorky klavíra. Hodnota platí len pre
presne tú verziu, pre ktorú bola overená. Komponent potom dostane licenciu,
`redimo:licence-review`, `redimo:licence-evidence` (zdroj a začiatok jeho
SHA-256) a prípadne `redimo:licence-note`. Iná verzia ponechá
`NOASSERTION` a dostane `redimo:licence-verified-version`. Pri zmene pinu sa
preto licencia musí overiť znova a tabuľka sa musí doplniť.

- Grok CLI ostáva `NOASSERTION`: zdroj je Apache-2.0, podmienky binárky nie
  sú overené.
- Antigravity má `LicenseRef-Google-Antigravity-Terms`, teda podmienky
  Google.
- Vzorky Splendid Grand Piano majú `LicenseRef-PublicDomain-claimed` s
  citáciou upstream README, nie CC0. Hodnota „Public Domain“ z locku sa
  tiež zapíše ako `LicenseRef-PublicDomain-claimed`, nie ako CC0. Od
  2001518 vydanie túto banku nemá a `THEME-NOTICES.txt` ju neuvádza, preto
  sa v SBOM nového vydania neobjaví. Pri staršom vydaní, ktoré ju ešte
  uvádza, sa zapíše ako predtým.
- Klavír od 2001518 je komponent `VCSL Grand Piano, Steinway B` (názov
  priečinka vo VCSL). Verzia je commit zdroja z `THEME-NOTICES.txt`,
  licencia `CC0-1.0`, dodávateľ `Versilian Studios LLC` a odkaz typu `vcs`
  na zdroj.
- Pri modeli Whisper turbo je pôvodný model OpenAI uvedený ako
  `pedigree.ancestors`.

Každý komponent má `redimo:usage`:

- `test` pre skúšobné a QA cesty;
- `build` pre zostavovacie nástroje a vývojové balíky;
- `dokumentácia` pre README, licencie, oznámenia a Markdown;
- `runtime` vo všetkých ostatných prípadoch.

Komponent bez doloženej licencie dostane
`redimo:licence-flag=none`. GPL, AGPL a LGPL dostanú
`redimo:licence-flag=copyleft`. Po úspešnom behu sa na štandardný chybový
výstup vypíšu počty oboch skupín a celkový počet komponentov; samotný JSON
tým nie je znečistený.

## Metadáta a reprodukovateľnosť

Metadáta obsahujú UTC čas generovania, názov a verziu generátora, relatívnu
cestu k použitému `SHA256SUMS`, SHA-256 tohto inventára, stav kontroly
súborov, potvrdenie nulového sieťového prístupu a prípadný git commit.
Absolútna vstupná cesta ani URL závislostí sa do SBOM neukladajú.

Komponenty, vlastnosti, licencie a hashe sú zoradené a `bom-ref` vzniká
deterministicky z identity komponentu. Dva behy nad rovnakým stromom preto
dajú rovnaký dokument okrem `metadata.timestamp`.

Pre bajtovo zhodný výstup nastav `SOURCE_DATE_EPOCH` (sekundy od 1. 1. 1970
UTC). Generátor ho použije ako `metadata.timestamp`; bez neho zapíše aktuálny
čas. Vygenerovaný `sbom.json` je výstup vydania a do repozitára sa necommituje.

Generátor nič nesťahuje, nespúšťa inštalátory a nečíta premenné s
prihlasovacími údajmi. Do výstupu prenáša iba relatívne názvy z inventára a
statické metadáta balíkov; nevkladá obsah súborov, URL, tajomstvá ani
absolútne používateľské cesty.

## Kontrolná ukážka

`ukazka-sbom.json` je vytvorená príkazom:

```powershell
python prenos\sbom\gen_sbom.py . --commit e6ef27e235d126f76b726a32254390ee6b9cff05 -o prenos\sbom\ukazka-sbom.json
```

Ukážka patrí ku konkrétnemu SHA-256 súboru
`foundation/SHA256SUMS` uvedenému priamo v jej metadátach. Pri zmene
inventára treba ukážku vygenerovať znova.
