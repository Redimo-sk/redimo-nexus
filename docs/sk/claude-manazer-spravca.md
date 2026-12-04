# Terminál manažéra Claude: kroky správcu

*English: [../claude-manager-admin.md](../claude-manager-admin.md)*

Stránka uvádza, čo robí vlastník v konzole a čo ešte robí správca inštalácie na uzle, aby jeden
manažér Claude dostal Unix miesto, projektovú rolu a pracovnú reláciu. Časť správcu je obmedzená
na jeden Unix účet, jedno vybrané pripojenie Claude a vlákna jedného projektu. Nikto nezbiera cudzí
účet, heslo, token ani kľúč: osoba sa prihlási len v oficiálnej aplikácii Claude Code pod svojím
Unix účtom a so svojím predplatným Claude. Claude sa nikdy nepripája cez API kľúč.

## V konzole (vlastník, bez prístupu k databáze)

1. Otvor terminál manažéra (port 8444) a spusti Claude Code. Prihlás sa účtom Claude, ktorý má
   predplatné. Terminál ohlási prihlásenie a Nexus zaznamená generáciu vybraného pripojenia
   (`readiness_personal_transition`, `readiness_local_report`).
2. V prvom rozhovore vyber Claude za manažéra. Tým sa otvorí vlákno manažéra
   (`owner_manager_thread`).
3. V registri organizácie pridaj manažéra do projektu
   (`POST /project-membership`, `owner_edit_project_manager`). To je projektová rola.

## Na uzle (správca, miestny soket ako root)

Konzola tieto kroky zatiaľ nevie. Urob ich raz pre každé miesto, podľa možnosti v jednej transakcii.
`<login>` je Unix účet, pod ktorým beží Claude Code, `<cid>` vybrané pripojenie z kroku 1,
`<project>` projekt z kroku 3.

1. Prihlásenie do databázy bez hesla: `CREATE USER IF NOT EXISTS '<login>'@'localhost' IDENTIFIED VIA unix_socket`.
2. Oprávnenia: príkazy z `nexus_mcp.manager_grant_statements('<login>')` a `EXECUTE` na
   `mcp_terminal_offer`, `mcp_terminal_confirm_offer`, `mcp_terminal_confirm`,
   `mcp_terminal_launch_scope` a `mcp_terminal_resume_scope`. Žiadna tabuľka, pohľad, rola ani
   procedúra `agent_task_*`. Len keď vlastník pre toto miesto zapne verejné prevzatie, aj `EXECUTE`
   na `agent_public_pickup` a `agent_reply_public` pre ten istý login.
3. Identita agenta pripojenia `<cid>` (`readiness_connection.agent_id`): úroveň dôvery `D2`, jeden
   riadok `task_agent_binding` pre `<login>` a riadky `task_agent_scope` len pre vlákna projektu
   `<project>`.
4. Nominácia: jeden riadok `mcp_terminal_account` (`<cid>`, `<login>`, bez odtlačku účtu)
   s ohraničeným `valid_until`.

Kroky 1 až 4 sú jeden príkaz ako root na uzle (idempotentný, vypíše jeden riadok JSON a nikdy
nepracuje s odtlačkom účtu, heslom, tokenom ani kľúčom):

```
python3 -I -B tools/claude-manager-seat.py grant --login <login> --connection <cid> --project <project> --valid-until 'YYYY-MM-DD HH:MM:SS'
python3 -I -B tools/claude-manager-seat.py revoke --login <login> --connection <cid>
```

CREATE USER a GRANT v MariaDB robia implicitný commit, preto riadky nasledujú v jednej transakcii;
pri jej zlyhaní skript odvolá granty, ktoré pridal, a zruší prihlásenie, ktoré vytvoril.
Overuje ho `tools/test_claude_manager_seat.py` v jednorazovej databáze.

## V termináli (držiteľ miesta)

Spúšťač terminálu manažéra (`claude_manager_scope.py`) ukáže nomináciu (`mcp_terminal_offer`).
Potvrdenie zapíše pozorovaný odtlačok účtu (`mcp_terminal_confirm_offer`). Každé spustenie potom
dostane spúšťací lease (`mcp_terminal_launch_scope`), ktorý pripojí miestny MCP server. To je
pracovná relácia.

## Odvolanie

Nastav `valid_until` nominácie na aktuálny čas, ukonči riadok `task_agent_binding`, v konzole
odober členstvo v projekte a zruš prihlásenie do databázy. Nové prihlásenie vytvorí novú generáciu,
ktorá potrebuje novú nomináciu.

## Dôkaz

`tools/test-manager-bootstrap.sh first-team-http` urobí tieto kroky v súkromnej MariaDB
(`tools/test_first_terminal_address.py`) a overí potvrdenie, lease, vypršanie, rotáciu a odmietnutie
nejednoznačného lease.
