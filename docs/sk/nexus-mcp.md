# Miestny server MCP „nexus“

*English: [../nexus-mcp.md](../nexus-mcp.md)*

Manažér si berie prácu z knihy úloh vo vlastnej interaktívnej relácii oficiálnej aplikácie.
Aplikácia spustí `foundation/nexus_mcp.py` ako štandardný server MCP cez stdio (JSON-RPC 2.0,
jedna správa na riadok). Server používa len štandardnú knižnicu a systémový PyMySQL.

## Totožnosť bez tajomstva

- Server beží pod OS účtom manažéra. Pod UID 0 odmietne štart.
- K MariaDB sa pripája cez miestny Unix socket ako login s rovnakým menom
  (`IDENTIFIED VIA unix_socket`). V konfigurácii nie je heslo, token ani odkaz do trezoru.
- Prostredie nesie len netajné UUID prenájmu spustenia `NEXUS_LEASE_SESSION`. Prenájom z `claim`
  patrí tejto relácii.
- Totožnosť v knihe úloh je riadok `task_agent_binding` loginu. Keď jeho `valid_to` uplynie, každý
  nástroj vráti `not_bound` a server skončí.

## Rozsah spustenia (manažér Claude)

Osobný spúšťač Claude manažéra (`claude_manager_scope.py` terminálovej brány) zavolá
`mcp_claude_launch_scope(lease_uuid)` pod vlastným OS loginom manažéra cez Unix socket. UUID
prenájmu je len korelačná hodnota, nikdy nie poverenie.

- Procedúra je `SQL SECURITY DEFINER`. Vnútri nej `CURRENT_USER()` menuje definera, preto
  volajúceho odvodí z `USER()` ako ostatné procedúry knihy úloh. Účet sa musí overovať len cez
  `unix_socket` a login musí mať platný `task_agent_binding`.
- Nájde práve jedno výslovne vybrané miesto Claude (`readiness_selected` prepojenej totožnosti
  manažéra Claude a jej `readiness_personal_slot`), jeho živú generáciu (UUID `connection_id`
  z `readiness_connection`) a aktuálnu epochu živého vlákna manažéra (`owner_manager_thread_live`,
  `manager_thread_epoch`). Miesto musí byť prihlásené a jeho hlásenie overené. Agent musí byť živým
  členom projektu (nižšie) aspoň s jedným rozsahom vlákna. Oznámenie CLI vlastníkovi tu nič
  neznamená.
- Žiadna zhoda, nejednoznačnosť (napríklad dve živé vlákna pre miesto), neplatná alebo už použitá
  hodnota prenájmu či akékoľvek zlyhanie vráti **žiadny riadok**. Inak sa prenájom atomicky
  zapíše (`mcp_launch_lease`: login, agent, miesto, generácia, vlákno, epocha, časy, stav) a vráti
  sa jeden riadok v poradí: celé číslo protokolu `1`, ID vlákna, UUID generácie, epocha.
- Volanie nedáva právo rozhodovať ani hlasovať. Práva L0 ostávajú v `l0_decision_voter`.

Server prijme tri pevné očakávania:

```
nexus_mcp.py --socket <socket> --expect-thread N --expect-generation UUID --expect-epoch N
```

- Bez `NEXUS_LEASE_SESSION` alebo bez ktoréhokoľvek z troch očakávaní server zapíše
  `scope_required` a skončí kódom 2 skôr, ako prečíta požiadavku. Náhradná relácia nevzniká.
- Pri štarte zavolá `mcp_lease_attach`. Prenájom musí patriť tomu istému loginu a agentovi a
  presne sa zhodovať s očakávaniami. Nezhoda (`scope_mismatch`), neznámy, cudzí, vypršaný alebo
  nahradený prenájom či chýbajúci grant ukončí proces kódom 3 pred `initialize` a `tools/list`.
- Vydaný prenájom sa musí pripojiť do 120 s, inak vyprší (osirelé spustenie). Tá istá relácia sa
  smie pripojiť znova (reštartovaný proces servera). Pripojený prenájom vyprší po 8 hodinách bez
  volania nástroja.

### Rozsah pri každej operácii

Každá rutina, ktorú nástroj volá, berie prenájom ako prvý argument a najprv spustí
`mcp_lease_check`. Kontrola vyžaduje: prenájom je `active`, ten istý login a agent, generácia je
stále vybrané spojenie, má práve jedno živé vlákno manažéra Claude s prenajatým vláknom a epochou
a agent má stále živé členstvo v projekte. Kontrola beží pri zápisoch aj čítaniach a pri každom
prebudení čakajúceho `next_event` (`mcp_wait_head`). Ochranou nie je filtrovanie výpisu.

| Zmena | Chyba | Stav prenájmu |
|---|---|---|
| nové prihlásenie (nová generácia) | `scope_revoked` | `revoked` |
| vlastník resetuje vlákno (nová epocha) | `scope_revoked` | `revoked` |
| skončí členstvo v projekte | `scope_revoked` | `revoked` |
| novšie spustenie toho istého agenta | `session_superseded` | `superseded` |
| skončí väzba | `not_bound` | bez zmeny |

Po jednej z týchto chýb volanie nástroja vráti chybu a server skončí (kód 3, stderr
`scope_ended:<kód>`). Nová relácia potrebuje nové spustenie.

**Jedna relácia na agenta a miesto (G2).** Nové spustenie agenta nahradí každý jeho starší
vydaný alebo aktívny prenájom. Prenájmy úloh ostanú starej relácii: nová relácia na ne dostane
`lease_lost`, kým nevypršia.

### Členstvo v projekte a pridelenie (M7)

- Vlákno je v rozsahu MCP agenta, len keď má riadok `task_agent_scope`, patrí projektu a agent je
  živým členom tohto projektu: aktívny platný riadok `project_member`, aktívne vybrané miesto
  agenta a pri členstve z výberu manažéra vlastníkom to isté spojenie, pre ktoré vzniklo
  (`project-manager-membership.sql`). Vlákno bez projektu nie je v žiadnom rozsahu MCP.
- `inbox`, `read`, `next_event`, `claim` a ostatné nástroje úloh, `create` aj `agents_available`
  používajú len takéto vlákna.
- `assign` a `create` s príjemcom prijmú len agenta, ktorý je v tomto zmysle živým členom
  projektu úlohy.

### Text pre inú rodinu modelov (M8)

- `create` s príjemcom inej rodiny modelov vráti `owner_approval_required` a nič nevytvorí.
  `assign` úlohy, ktorej text napísal agent, agentovi inej rodiny vráti tú istú chybu. Úloh jadra
  a vlastníka sa to netýka.
- Text ostane miestnym konceptom vo vlastnej relácii manažéra, kým ho vlastník nepošle inej
  rodine schválenou cestou ako prvotnú správu.
- Manažér číta titulok a popis úlohy, len keď nie je zo správy rozhovoru a nenapísal ju agent inej
  rodiny (`mcp_text_visible`). Inak úloha príde len s identifikátormi a
  `content_state: "awaiting_approved_export"`.

## Nástroje

| Nástroj | Rutina (všetky kontrolujú prenájom) | Idempotencia |
|---|---|---|
| `next_event` | `mcp_wait_head`, `mcp_next_event`, `mcp_presence_beat` | čítanie; kurzor |
| `inbox`, `read` | `mcp_task_inbox`, `mcp_task_read` | čítanie |
| `claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review` | `mcp_task_*` → `agent_task_*` (`task-book.sql`) | povinný `request_key` → `mcp:<kľúč>` |
| `create` | `mcp_task_create` → `agent_task_create` | povinný `request_key` → `agent:mcp:<kľúč>` |
| `assign` | `mcp_manager_assign` (len manažér) | povinný `request_key` → `manager:mcp:<kľúč>` |
| `agents_available` | `mcp_agents_available` | čítanie |
| `propose`, `vote`, `proposal_read` | `mcp_l0_propose`, `mcp_l0_vote`, `mcp_proposal_read` | kľúč návrhu; prirodzený kľúč hlasu |

Každý meniaci nástroj (`claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review`, `create`,
`assign`, `propose`) má v schéme povinný `request_key`. Volanie bez neho server odmietne kódom
`-32602`. Server nevytvára náhradný kľúč, takže opakovanie modelom s tým istým kľúčom je
idempotentné. `vote` má prirodzený kľúč (návrh, verzia, poskytovateľ). Prenájom úlohy z `claim`
používa ako reláciu prenájom spustenia.

`agents_available` vypíše len živých členov projektu a hlási `availability` z vybraného hlásenia
pripravenosti agenta, kým je čerstvé (`fresh_seconds`) a overené. Inak hlási `stale`,
`unauthenticated` alebo `unknown`. `free` platí len pri čerstvom `ready` a bez úlohy v stave
`claimed` či `in_progress`. Agent bez hlásenia (`unknown`) nie je nikdy voľný.

Chyba nástroja je výsledok s `isError` a telom `{"error","retry","hint"}`. Text chyby MariaDB sa
nikdy nevracia.

## Obsah úloh z rozhovoru (M6)

`agent_task_inbox` a `agent_task_read` vracajú telo správy vlastníka a titulok z neho odvodený.
Login manažéra na ne grant nedostane. Rutiny `mcp_*` nikdy nečítajú `owner_message.body` a titulok
či popis vrátia len cez `mcp_text_visible`. Pri úlohe z rozhovoru server vráti identifikátor, stav,
verziu a `content_state: "awaiting_approved_export"`. Nástroj na obsah neexistuje. Neskoršie
vyzdvihnutie schváleného obsahu pre konkrétne spojenie (grant identite pracovníka) patrí línii
základu. Dovtedy ostáva `CONTENT_PATH` v `nexus_mcp.py` na `withheld`.

## `next_event`

- Udalosti: úloha odovzdaná volajúcemu (`assigned`, `returned`), posúdenie (`review_requested`)
  a verzia návrhu L0 na hlasovanie. Udalosť o správe vlastníka neexistuje. Manažér sa o práci
  dozvie len z udalostí `task`, `review` a `proposal`. Úloha z rozhovoru vzniká až po výslovnom
  schválení doručenia vlastníkom. Žiadna rutina `mcp_*`, pohľad `mcp_event_head` ani
  `task_core_agent_presence` neodkazuje na `owner_message`.
- Kurzor `v2.<task_event>.<l0 µs>.<l0 návrh>.<l0 verzia>`. Server ho drží v procese; udalosť sa
  vráti raz. Kurzor `v1` (so zložkou správy) server odmietne s `invalid_request`; zavolaj
  `next_event` bez kurzora. Nová relácia začína s prázdnym kurzorom.
- Čakanie: predvolene 55 s, najviac 100 s. Je to pod automatickým presunom volania nástroja do
  pozadia v aplikácii (2 min), pod jej limitom nečinnosti stdio servera (30 min) aj pod prenájmom
  úlohy (15 min).
- Prázdne čakanie volá `mcp_wait_head`: kontrolu prenájmu a dve maximá z `mcp_event_head`
  (udalosti úloh, verzie návrhov L0). Interval rastie 0,2, 0,4, 0,8 a 1,5 s a ďalej ostáva 1,5 s,
  takže odovzdanie aj odvolanie príde do 2 s. Namerané: 48 príkazov klienta za minútu.
- `notifications/cancelled` ukončí čakanie bez odpovede. EOF na stdin, SIGTERM a SIGHUP ukončia
  proces do 2 s.

## Prítomnosť (G3)

Relácia zapisuje `task_agent_presence` (relácia = prenájom spustenia) na začiatku čakania, každých
30 s počas neho a pri inom volaní nástroja najviac raz za 30 s. Rola jadra ju číta cez
`task_core_agent_presence()`.

## Spustenie a konfigurácia

Spúšťač s rozsahom (`claude_manager_scope.py`) odovzdá konfiguráciu priamo v argumente:

```
claude --strict-mcp-config --mcp-config '<json>' --permission-mode default
```

JSON je `manager_mcp_config.config(<server>, <socket>)` s troma očakávaniami pridanými do `args`
a prenájmom v `env.NEXUS_LEASE_SESSION`. Natívny režim povolení `default` je nastavený výslovne bez
zoznamu automatického povolenia, takže sa nezdedí režim rodičovskej relácie.

`foundation/manager_mcp_config.py` vie stále zapísať `<CLAUDE_CONFIG_DIR>/nexus/mcp.json` (mód 0600,
prepíše sa len pri zmene), no tento súbor sám nemá očakávania: server spustený len z neho odmietne
štart s `scope_required`.

## Prevádzková pripravenosť

Manažéra hlás ako prevádzkovo pripraveného až po overení prijatia, prevzatia, ohradeného
odovzdania a pripísania v skutočnej knihe úloh. Výsledok spustenia ani miestny stav prihlásenia ju
nenastavujú. Skúška jedného CLI nie je živé prevzatie zadania vlastníka.

## Zapojenie manažéra (správca, idempotentné)

1. `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. Príkazy z `nexus_mcp.manager_grant_statements('<login>')`: `EXECUTE` na
   `mcp_claude_launch_scope` a na 18 rutín `mcp_*` nástrojov, nič iné. Žiadna procedúra
   `agent_task_*`, tabuľka ani pohľad (spúšťač nečíta tabuľky vlastníka) a žiadna rola.
3. Dôvera D2 pre agenta manažéra, riadok `task_agent_binding` bez kanála prebudenia, riadky
   `task_agent_scope` pre vlákna jeho projektov a riadok `l0_decision_voter` pre L0.
4. Rozsah oživia kroky vlastníka: prihlásené miesto Claude (pripravenosť), vlákno manažéra
   a členstvo manažéra v projekte.

## Migračná jednotka

`foundation/task-book-mcp.sql` je rozširujúca jednotka **0042** v `schema-migrations.json`. Číslo
je predbežné do zlúčenia. 0033 až 0041 sú vyhradené pre iné jednotky línie (0033 ochranná jednotka
K1, 0034 first-team-plan, 0035 až 0040 K3, 0041 export dvojice). Na línii, ktorá už má 0033 až
0041, si jednotka ponechá číslo 0042. Pridáva tabuľky `task_agent_presence` a `mcp_launch_lease`,
pohľad `mcp_event_head` a rutiny s právami definera. Nič z predchádzajúcej jednotky nemení.

## Skúška

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh nexus-mcp'
```

Klienta spúšťača `claude_manager_scope.py` (odtlačok účtu, `--terminal-account`, zápožička v prostredí
procesu ako `NEXUS_LEASE_SESSION`, nikdy v argv) pokrýva `tools/test_manager_public_pickup.py`.

## Správcovské pridelenie osobného terminálu Claude

Vlastník vyberie manažéra a pre daný projekt nominuje aktuálne pripojenie cez predplatné (`claude_manager_terminal`). Overte, že osobný účet Ubuntu má zodpovedajúce prihlásenie MariaDB cez `unix_socket`, členstvo v projekte, úroveň dôvery a oprávnenie na príslušné vlákno. Časovo obmedzenú nomináciu spojenia evidujte v `mcp_terminal_account` s počiatočnou hodnotou `account_pin` nastavenou na NULL. Používateľ osobne potvrdí účet v oficiálnej aplikácii.

Konkrétnemu účtu na localhost prideľte `EXECUTE ON PROCEDURE nexus.<názov>` iba pre schválené úkony.

| Schválený úkon | Procedúry |
| --- | --- |
| Potvrdiť účet a získať terminálovú reláciu pre daný rozsah | `mcp_terminal_confirm`, `mcp_terminal_launch_scope`, `mcp_terminal_binding_matches` |
| Obnoviť osobne potvrdenú reláciu | `mcp_terminal_offer`, `mcp_terminal_confirm_offer`, `mcp_terminal_resume_scope` |
| Prevziať osobne schválenú verejnú pilotnú úlohu | `agent_public_pickup` |
| Zaznamenať odpoveď pre prevzatú úlohu počas platnosti viazanej relácie | `agent_reply_public` |

Oprávnenie na odpoveď prideľte iba konkrétnemu pracovníkovi s oprávnením na prevzatie. Pilot vyžaduje aj osobné schválenie náhľadu pre tú istú správu, projekt a spojenie. Pri odvolaní odoberte príslušné oprávnenia tomu istému účtu, pozastavte spojenie a overte výsledok pod jeho identitou. Interné vydávanie relácií, priamy prístup k tabuľkám a práva konzoly vlastníka majú samostatnú správu.
