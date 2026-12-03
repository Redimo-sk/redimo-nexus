# Hlasovanie manažérov L0+ a rozhodnutia vlastníka

*English: [../l0-decisions.md](../l0-decisions.md)*

Základ má jedného až troch manažérov L0+. O väčších zmenách rozhodujú ich hlasy alebo vlastník
inštalácie. Pravidlá sú v databáze (`foundation/l0-decisions.sql`). Zapisujú len procedúry
s právami definujúceho používateľa. Konzola ani manažér do tabuliek priamo nezapíšu.
`foundation/l0_decisions.py` je tenký klient.

## Kto rozhodne

| Druh (`kind`) | Situácia | Kto rozhodne |
|---|---|---|
| `routine` | bežný návrh | aspoň 2 schválenia na tej istej verzii a žiadne zamietnutie: 2 z 3, obaja z 2; pri 1 manažérovi vlastník |
| `serious` | závažný návrh alebo zmena v ekosystéme | všetci nakonfigurovaní manažéri na totožnej verzii; pri 1 manažérovi vlastník |
| `outage_fix` | závažná oprava pri preukázanom výpadku jedného uzla | 2 z 2 zostávajúcich manažérov (z 3) na totožnej verzii s aktívnym dôkazom výpadku, inak vlastník |
| `data_loss_restore` | obnova so stratou potvrdených údajov | len vlastník; hlasy manažérov sú poradné |
| `owner_personal` | osobné úkony vlastníka (prihlásenie, platba, súhlas) | len vlastník; hlasovanie sa nekoná |

Vlastník rozhodne aj vtedy, keď:
- nastane nezhoda (aspoň jeden hlas `reject`);
- všetci zahlasovali, ale schválení je málo;
- uplynie lehota a niektorý hlas chýba.

**Zmena na produkcii.** Návrh s príznakom `production` potrebuje aj schválenie inou rodinou
modelov, než má autor, alebo rozhodnutie vlastníka. Toto pravidlo sa vyhodnocuje oddelene od
počtu hlasov. Autor smie hlasovať, ale jeho hlas sa do tohto pravidla nepočíta. Neznáma rodina
(`other`) sa nikdy nepočíta ako iná.

**Verzie.** Každá zmena obsahu vytvorí novú nemennú verziu s vlastným odtlačkom. Platia len
hlasy na aktuálnej verzii s presným odtlačkom. Nová verzia ruší platnosť všetkých starších hlasov.
Rozhodnutie vlastníka aj vykonanie sú viazané na presný odtlačok. Vykonať sa smie len
schválená verzia.

## Identity a práva

- Register manažérov sa neduplikuje. Zoznam manažérov tvorí posledná potvrdená voľba vlastníka
  (`owner_setup_members`). S agentmi ju spája `owner_manager_identity`. Rodina modelov sa berie
  z `agent.model_family`. Ak je tam `other`, berie sa z `l0_provider_family` (len poskytovatelia
  vlastných modelov).
- Manažér koná len pod svojím miestnym prihlásením SQL. Správca naviaže prihlásenie na agenta
  manažéra v `l0_decision_voter` a pridelí rolu `nexus_l0_manager`. Inštalátor nenaviaže nikoho.
  Žiadna procedúra neberie identitu hlasujúceho ani vlastníka ako parameter.
- Rola `nexus_l0_manager` má `EXECUTE` na procedúry manažéra a `SELECT` na pohľad
  `l0_manager_proposals`. Na tabuľky práva nemá.
- Rola konzoly vlastníka `nexus_owner_console` má `EXECUTE` na `owner_l0_decide`
  a `l0_refresh` a `SELECT` na `owner_console_l0_decisions`. Prihlásenie naviazané ako manažér
  nemôže rozhodovať ako vlastník.

## Záznamy

| Tabuľka | Obsah |
|---|---|
| `l0_proposal` | kľúč idempotencie, druh, príznak produkcie, súhrn bez osobných údajov, autor (prihlásenie, agent, poskytovateľ, rodina), lehota, stav, `row_version` |
| `l0_proposal_version` | číslo verzie, kanonický obsah, SHA-256 `fingerprint`; nemenná |
| `l0_proposal_elector` | manažéri registrovaní pri vzniku návrhu |
| `l0_vote` | návrh, verzia, presný odtlačok, hlasujúci a rodina, `approve`/`reject`/`abstain`, dôvod, čas; jedinečný (návrh, verzia, manažér); nemenný |
| `l0_outage_evidence` | uzol, dotknutý manažér (voliteľne), čas, `evidence_sha256`, zdroj, kto zaznamenal, aktívny |
| `l0_owner_decision` | návrh, verzia, odtlačok, `approve`/`reject`, dôvod, vlastník, čas |
| `l0_execution` | konečne schválená verzia a odtlačok, vykonávateľ, začiatok, koniec, výsledok, `evidence_ref`; jedno na návrh, idempotentné podľa kľúča |
| `l0_verification` | kto overil (iné prihlásenie než vykonávateľ), dôkaz, `ok`/`failed` |
| `l0_decision_event` | udalosť s reťazou SHA-256 pri každej zmene návrhu (vzor `m3_task_event`) |

Stavy:
- `open` (otvorený);
- `approved` (schválený);
- `rejected` (zamietnutý);
- `escalated` (čaká na vlastníka);
- `owner_decided` (rozhodnutý vlastníkom);
- `executing` (vykonáva sa);
- `executed` (vykonaný);
- `verified` (overený);
- `failed` (zlyhal);
- `cancelled` (zrušený).

## Kanonický obsah

```
{"body":{...},"kind":"routine","production":false,"summary":"..."}
```

Ide o tvar `JSON_NORMALIZE`:
- kľúče sú zoradené;
- obsah nemá medzery;
- znaky UTF-8 nie sú escapované.

Povolené sú len escapovania `\"`, `\\`, `\n` a `\t`. Hodnoty smú byť reťazce, logické
hodnoty, `null`, zoznamy a objekty. Čísla sú zakázané, lebo ich MariaDB prepisuje. Odtlačok je
`SHA2(content,256)` a `l0_decisions.fingerprint()` vypočíta rovnakú hodnotu. Nekanonický text
databáza odmietne chybou `invalid_content`.

## Príklad

```python
import l0_decisions as l0
row = l0.propose(cur, "req-2026-12-03-zaloha", "routine", False,
                 "Zmena okna zálohy", {"plan": "Presunúť okno na 02:00"}, 86400)
l0.vote(cur, row["proposal_id"], row["version_no"], row["fingerprint"], "approve", "Plán som overil")
l0.status(cur, row["proposal_id"])          # stav, počty hlasov, aktuálny odtlačok
# konzola vlastníka
l0.owner_pending(cur)                        # aj na čítanie cez GET /l0-decisions
l0.owner_decide(cur, pid, version, fingerprint, "approve", "Súhlasím")
# po schválení
l0.execute_begin(cur, pid, version, fingerprint, "run-2026-12-03-01")
l0.execute_finish(cur, pid, "run-2026-12-03-01", "succeeded", "evidence:run-01")
l0.verify(iny_cur, pid, "ok", evidence_sha256)
```

Chybu vráti `DecisionError.code`. Príklady kódov:
- `fingerprint_mismatch`;
- `stale_version`;
- `vote_conflict`;
- `not_a_manager`;
- `owner_only`;
- `deadline_passed`;
- `voting_closed`;
- `not_approved`;
- `version_not_approved`;
- `verifier_must_differ`;
- `owner_decision_not_required`.

`l0_refresh()` eskaluje každý otvorený návrh, ktorému uplynula lehota. Hlas po lehote návrh
eskaluje a skončí chybou `deadline_passed`.

## Zaradenie do migrácií

`l0-decisions.sql` je jednotka druhu `expand` v `foundation/schema-migrations.json`, označená ako
`rerunnable`. Aplikuje ju `foundation/nexus_migrate.py` po predchádzajúcich jednotkách. Má
`"allow": ["blocking trigger"]`, lebo jej odmietajúce spúšťače chránia len nemennosť nových
tabuliek, ktoré táto jednotka vytvára; žiadnu existujúcu tabuľku nemení.

## Skúška

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh l0-decisions'
```
