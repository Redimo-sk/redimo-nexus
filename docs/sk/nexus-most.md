<!-- SPDX-License-Identifier: CC-BY-4.0 -->
# Claude Code ako manažér Nexusu: `nexus-most`

`nexus-most` pripojí oficiálny Claude Code CLI k mostu ručných správ
(`addressed_message_bridge.py`, jednotka 0064). Funguje s akýmkoľvek účtom, ktorým sa používateľ
prihlásil; nič nekontroluje, čí je to účet. Ten istý profil poslúži každému klientovi MCP s hákmi.

## Jeden príkaz, dve úlohy

| Volanie | Spúšťa | Čo robí |
|---|---|---|
| `nexus-most mcp` | Claude Code ako server MCP `nexus-bridge` | Spustí most ako svoje dieťa s `--connection-id` z profilu, prečíta jeho riadok `bridge_peer <db> <inkarnácia>`, odovzdá ho nastavenému registrátorovi (stdin: riadok peer, relácia, spojenie; návrat 0 = žiadosť prijatá, len signál) a potom prenáša riadky MCP bez zmeny. Sám sa pýta `bridge_read` (vlastné id, klientovi ich neposiela) a výsledky `bridge_read`, `bridge_ack` a `bridge_reply` zapisuje do stavového súboru. |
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

Návratový kód `register_command` a všetko, čo vypíšu háky, sú signály, nie dôkaz.
Ani jedno nedokazuje, že tento proces mosta patrí tejto relácii. Dôkaz dáva len spúšťač alebo
registrátor, ktorý oba pôvodné procesy spustil a stále ich vlastní (alebo vopred dohodnutý kanál
overený takým rodičom). Stav pre ľudí, napríklad „pracuje“, musí pochádzať od tohto vlastníka
a sám exspirovať; hák oň len žiada.

Registrátor je nezávislá autorita kontraktu mosta: overí principála Unix socketu a vlastníka
zámku `nexus.bridge.<inkarnácia>` a zavolá `bridge_register_local` (jednotka 0064,
`tools/pending-migrations/local-bridge-registrar.md`). Registruje len registrátor; `nexus-most`,
jeho háky ani model nikdy. Kým nie je schválené odovzdanie pôvodných procesov, registrátor je
v prevádzke nedostupný.

`nexus-most` to ohlási a neobchádza:

- `register_command` je `null`, chýba, neexistuje alebo nie je spustiteľný, alebo skončí kódom 75
  (EX_TEMPFAIL): stav `unavailable`, kód `bridge_registrar_unavailable`; most sa nespustí (alebo
  sa zastaví) a `nexus-most mcp` skončí kódom 78.
- Iný nenulový návrat: stav `refused`, kód `bridge_registration_refused`.
- V oboch stavoch `SessionStart` a `UserPromptSubmit` pridajú jeden pevný riadok (bez textu správy,
  bez výzvy skúšať most) a `Stop` nikdy neblokuje.

## Skúšky

- `python3 -B tools/test_nexus_most.py`: sprostredkovateľ a háky proti náhrade mosta (bez DB).
- `tools/test_provider_bridge_live.py`: linka poskytovateľa proti skutočnému mostu a MariaDB
  (root, `test-manager-bootstrap.sh <prefix> provider-bridge-live`; registrátor sa simuluje len
  v tejto izolovanej DB, rovnako ako pri `addressed-message-bridge`).
