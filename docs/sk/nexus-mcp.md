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
| `claim`, `heartbeat`, `submit`, `release`, `ask_human`, `review` | `agent_task_*` (`task-book.sql`) | `request_key` → `mcp:<kľúč>` |
| `create` | `agent_task_create` | `agent:mcp:<kľúč>` |
| `assign` | `mcp_manager_assign` (len manažér) | `manager:mcp:<kľúč>` |
| `agents_available` | `mcp_agents_available` | čítanie |
| `propose`, `vote`, `proposal_read` | `l0_propose`, `l0_vote`, pohľad `l0_manager_proposals` | kľúč návrhu; prirodzený kľúč hlasu |

Chyba nástroja je výsledok s `isError` a telom `{"error","retry","hint"}`. Text chyby MariaDB sa
nikdy nevracia.

## Obsah úloh z rozhovoru

`agent_task_inbox` a `agent_task_read` vracajú telo správy vlastníka a titulok z neho odvodený.
Login manažéra na ne grant nedostane. Procedúry `mcp_*` nikdy nečítajú `owner_message.body`
a titulok či popis vrátia len pri úlohe s `message_id IS NULL`. Pri úlohe z rozhovoru server vráti
identifikátor, stav, verziu a `content_state: "awaiting_approved_export"`. Prepnutie na schválenú
cestu exportu je jediná konštanta `CONTENT_PATH` v `nexus_mcp.py`.

## `next_event`

- Udalosti: úloha odovzdaná volajúcemu (`assigned`, `returned`), posúdenie (`review_requested`),
  verzia návrhu L0 na hlasovanie, správa vlastníka vo vláknach volajúceho (len identifikátory).
- Kurzor `v1.<task_event>.<správa>.<l0 µs>.<l0 návrh>.<l0 verzia>`. Server ho drží v procese;
  udalosť sa vráti raz.
- Čakanie: predvolene 55 s, najviac 100 s. Je to pod automatickým presunom volania do pozadia
  (2 min), pod limitom nečinnosti stdio servera (30 min) aj pod prenájmom úlohy (15 min).
- Prázdne čakanie číta tri maximá pohľadu `mcp_event_head`. Odstup rastie 0,2, 0,4, 0,8 a 1,5 s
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

Spúšťač potom spustí aplikáciu s
`--mcp-config <súbor> --strict-mcp-config --allowedTools "mcp__nexus__*"`.

## Zapojenie manažéra (správca, idempotentne)

1. `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. Príkazy z `nexus_mcp.manager_grant_statements('<login>')`. Grantujú procedúry `mcp_*`,
   zapisovacie procedúry `agent_task_*`, `SELECT` na `mcp_event_head` a rolu `nexus_l0_manager`
   ako predvolenú. Negrantujú `agent_task_inbox` ani `agent_task_read`.
3. Dôvera D2 pre agenta manažéra, riadok `task_agent_binding` bez kanála budenia, riadky
   `task_agent_scope` pre jeho vlákna a riadok `l0_decision_voter`.

## Skúška

```
docker run --rm --privileged -v "$PWD":/src:ro -w /src nexus-zaklad-test:noble \
  bash -c 'B=/usr bash tools/test-manager-bootstrap.sh nexus-mcp'
```
