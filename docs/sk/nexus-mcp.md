# Miestny server MCP „nexus“

*English: [../nexus-mcp.md](../nexus-mcp.md)*

Manažér si berie prácu z knihy úloh vo vlastnej interaktívnej relácii oficiálnej aplikácie.
Aplikácia spustí `foundation/nexus_mcp.py` ako štandardný server MCP cez stdio (JSON-RPC 2.0,
jedna správa na riadok). Server používa len štandardnú knižnicu a systémový PyMySQL.

## Totožnosť bez tajomstva

- Server beží pod OS účtom manažéra. Pod UID 0 odmietne štart.
- K MariaDB sa pripája cez miestny Unix socket ako login s rovnakým menom
  (`IDENTIFIED VIA unix_socket`). V konfigurácii nie je heslo, token ani odkaz do trezoru.
- Prostredie nesie len netajné UUID relácie `NEXUS_LEASE_SESSION`. Prenájom z `claim` patrí tejto
  relácii.
- Totožnosť v knihe úloh je riadok `task_agent_binding` loginu. Keď jeho `valid_to` uplynie, každý
  nástroj hneď vráti `not_bound`.

## Nástroje

| Nástroj | Procedúra | Idempotencia |
|---|---|---|
| `next_event` | `mcp_event_head` (pohľad), `mcp_next_event`, `mcp_presence_beat` | čítanie; kurzor |
| `inbox`, `read` | `mcp_task_inbox`, `mcp_task_read` | čítanie |
| `claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review` | `agent_task_*` (`task-book.sql`) | povinný `request_key` → `mcp:<kľúč>` |
| `create` | `agent_task_create` | povinný `request_key` → `agent:mcp:<kľúč>` |
| `assign` | `mcp_manager_assign` (len manažér) | povinný `request_key` → `manager:mcp:<kľúč>` |
| `agents_available` | `mcp_agents_available` | čítanie |
| `propose`, `vote`, `proposal_read` | `l0_propose`, `l0_vote`, pohľad `l0_manager_proposals` | kľúč návrhu; prirodzený kľúč hlasu |

Každý meniaci nástroj (`claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review`, `create`,
`assign`, `propose`) má v schéme povinný `request_key`. Volanie bez neho server odmietne kódom
`-32602`. Server nevytvára náhradný kľúč, takže opakovanie modelom s tým istým kľúčom je
idempotentné. `vote` má prirodzený kľúč (návrh, verzia, poskytovateľ).

`agents_available` hlási `availability` z vybraného hlásenia pripravenosti agenta, kým je čerstvé
(`fresh_seconds`) a overené. Inak hlási `stale`, `unauthenticated` alebo `unknown`. `free` platí
len pri čerstvom `ready` a bez úlohy v stave `claimed` či `in_progress`. Agent bez hlásenia
(`unknown`) nie je nikdy voľný.

Chyba nástroja je výsledok s `isError` a telom `{"error","retry","hint"}`. Text chyby MariaDB sa
nikdy nevracia.

## Obsah úloh z rozhovoru

`agent_task_inbox` a `agent_task_read` vracajú telo správy vlastníka a titulok z neho odvodený.
Login manažéra na ne grant nedostane. Procedúry `mcp_*` nikdy nečítajú `owner_message.body`
a titulok či popis vrátia len pri úlohe s `message_id IS NULL`. Pri úlohe z rozhovoru server vráti
identifikátor, stav, verziu a `content_state: "awaiting_approved_export"`. Prepnutie na schválenú
cestu exportu je jediná konštanta `CONTENT_PATH` v `nexus_mcp.py`.

## `next_event`

- Udalosti: úloha odovzdaná volajúcemu (`assigned`, `returned`), posúdenie (`review_requested`)
  a verzia návrhu L0 na hlasovanie. Udalosť o správe vlastníka neexistuje. Manažér sa o práci
  dozvie len z udalostí `task`, `review` a `proposal`. Úloha z rozhovoru vzniká až po výslovnom
  schválení doručenia vlastníkom. Žiadna rutina `mcp_*`, pohľad `mcp_event_head` ani
  `task_core_agent_presence` neodkazuje na `owner_message`.
- Kurzor `v2.<task_event>.<l0 µs>.<l0 návrh>.<l0 verzia>`. Server ho drží v procese; udalosť sa
  vráti raz. Kurzor `v1` (so zložkou správy) server odmietne s `invalid_request`; zavolaj
  `next_event` bez kurzora.
- Čakanie: predvolene 55 s, najviac 100 s. Je to pod automatickým presunom volania do pozadia
  (2 min), pod limitom nečinnosti stdio servera (30 min) aj pod prenájmom úlohy (15 min).
- Prázdne čakanie číta dve maximá pohľadu `mcp_event_head` (udalosti úloh, verzie návrhov L0). Odstup rastie 0,2, 0,4, 0,8 a 1,5 s
  a ostáva 1,5 s, takže pridelenie príde do 2 s. Namerané: 49 dopytov za minútu, každý jedno
  vyhľadanie v indexe.
- Každých 30 s čakajúca relácia zapíše `task_agent_presence`. Rola jadra ho číta cez
  `task_core_agent_presence()`.
- `notifications/cancelled` ukončí čakanie bez odpovede. EOF na stdin, SIGTERM a SIGHUP ukončia
  proces do 2 s.

## Konfigurácia v profile manažéra

Spúšťač relácie spustí pod účtom manažéra `foundation/manager_mcp_config.py`. Ten zapíše
`<CLAUDE_CONFIG_DIR>/nexus/mcp.json` (práva 0600, prepíše ho len pri zmene):

```json
{"mcpServers":{"nexus":{"type":"stdio","command":"/usr/bin/python3",
 "args":["-I","-B","/opt/redimo-nexus/current/nexus_mcp.py","--socket","/run/mysqld/mysqld.sock"],
 "env":{"NEXUS_LEASE_SESSION":"${NEXUS_LEASE_SESSION}"},"timeout":150000}}}
```

Spúšťač potom spustí aplikáciu s výslovným režimom povolení, aby sa nezdedil režim rodičovskej
relácie, a len s nástrojmi nexus:

```
claude --session-id <UUID> --mcp-config <súbor> --strict-mcp-config \
  --permission-mode default --tools "" --allowedTools "mcp__nexus__*"
```

`NEXUS_LEASE_SESSION` je to isté UUID ako `--session-id`.

## Zapojenie manažéra (správca, idempotentne)

1. `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. Príkazy z `nexus_mcp.manager_grant_statements('<login>')`. Grantujú procedúry `mcp_*`,
   zapisovacie procedúry `agent_task_*`, ktoré nástroje používajú, `SELECT` na `mcp_event_head`
   a rolu `nexus_l0_manager` ako predvolenú. Negrantujú `agent_task_inbox`, `agent_task_read`
   ani `agent_task_cancel`.
3. Dôvera D2 pre agenta manažéra, riadok `task_agent_binding` bez kanála budenia, riadky
   `task_agent_scope` pre jeho vlákna a riadok `l0_decision_voter`.

## Jednotka migrácie

`foundation/task-book-mcp.sql` je jednotka `expand` **0042** v `schema-migrations.json`. Číslo je
predbežné do zlúčenia. 0033 až 0041 patria iným jednotkám línie (0033 ochranná jednotka K1, 0034
first-team-plan, 0035 až 0040 K3, 0041 export na dvojicu). Na línii, ktorá už má 0033 až 0041,
ostáva jednotke číslo 0042.

## Skúška

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh nexus-mcp'
```
