<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Claude Code ako manažér Nexusu: `nexus-most`

`nexus-most` pripojí oficiálny Claude Code CLI k mostu ručných správ
(`addressed_message_bridge.py`, jednotka 0064). Funguje s akýmkoľvek účtom, ktorým sa používateľ
prihlásil; nič nekontroluje, čí je to účet. Ten istý profil poslúži každému klientovi MCP s hákmi.

## Jeden príkaz, dve úlohy

| Volanie | Spúšťa | Čo robí |
|---|---|---|
| `nexus-most mcp` | Claude Code ako server MCP `nexus-bridge` | Spustí most ako svoje dieťa s `--connection-id` z profilu, prečíta jeho riadok `bridge_peer <db> <inkarnácia>`, odovzdá ho nastavenému registrátorovi (stdin: riadok peer, relácia, spojenie; návrat 0 = zaregistrované) a potom prenáša riadky MCP bez zmeny. Sám sa pýta `bridge_read` (vlastné id, klientovi ich neposiela) a výsledky `bridge_read`, `bridge_ack` a `bridge_reply` zapisuje do stavového súboru. |
| `nexus-most hook SessionStart` | hák Claude Code | Povie modelu reláciu, spojenie a čakajúcu správu aj s presnými volaniami. |
| `nexus-most hook UserPromptSubmit` | hák Claude Code | To isté, len keď správa čaká. |
| `nexus-most hook Stop` | hák Claude Code | Nedovolí skončiť ťah, kým schválená správa nemá odpoveď (`decision: block`); pri `stop_hook_active` nikdy neblokuje. |

Na jednu pracovnú reláciu beží jeden proces mosta (`bridge_live_peer` má kľúč `session_id`),
preto háky vlastný most neotvárajú; čítajú len stavový súbor.

## Nastavenie (v kóde nič natvrdo)

- `NEXUS_LEASE_SESSION` pri spustení: pracovná relácia (UUID).
- `NEXUS_MOST_PROFILE`: cesta k profilu JSON (vzor `foundation/nexus-most.profile.example.json`):
  `connection_id`, `bridge_command`, `bridge_env`, `register_command`, `state_dir`,
  `poll_seconds`, `timeout_seconds`. Pri viacerých účtoch má každý účet vlastný profil
  a spojenie; každý riadok háku aj každá odpoveď nesie ID tohto spojenia.
- `NEXUS_MOST_PYTHON`: interpret pre obal `nexus-most` (predvolene `python3`).
- Nastavenie Claude Code: `foundation/nexus-most.claude-settings.json` (server MCP a tri háky).

Stavový priečinok patrí bežiacemu účtu s právami 0700 a nesmie byť v `/run` ani `/dev/shm`;
súbor (0600) obsahuje len id a kurzory, nikdy text správy. Pokazený profil klienta nikdy
nezablokuje: háky skončia s 0 bez výstupu a na stderr zapíšu pevný kód.

## Registrátor

Registrátor je nezávislá autorita kontraktu mosta: overí principála Unix socketu a vlastníka
zámku `nexus.bridge.<inkarnácia>` a vloží `bridge_live_peer`. Jednotka 0064 (24d78444) ho opisuje,
ale program registrátora neobsahuje; profil uvádza jeho príkaz.

## Skúšky

- `python3 -B tools/test_nexus_most.py`: sprostredkovateľ a háky proti náhrade mosta (bez DB).
- `tools/test_provider_bridge_live.py`: linka poskytovateľa proti skutočnému mostu a MariaDB
  (root, v `test-manager-bootstrap.sh addressed-message-bridge`).
