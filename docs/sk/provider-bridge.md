# Zapojenie mosta poskytovateľov

## Ručné prevzatie v lokálne prihlásenej relácii Claude

Dôveryhodný miestny spúšťač môže použiť `bridge_link.registered_stdio(start, provider, worker)`, keď je registrátor z revízie `5848d28a` nainštalovaný ako `local_bridge_registrar`. Odovzdáva jeho existujúci `ApprovedStart` a oba pôvodné objekty `subprocess.Popen`. Pri schválenom projekte 1 a vlákne 4 musí z toho istého miestneho prihlásenia pochádzať vlastník, UUID a generácia spojenia, pracovná relácia aj účty držiteľa a pracovníka. Samotné číslo projektu či identita z notebooku na vstup nestačia.

Prvý riadok stderr číta registrátor. Po registrácii klient otvorí MCP cez dosiaľ nepoužité binárne rúry stdin a stdout toho istého pracovníka. Ďalšie diagnostické výstupy a ukončenie procesov zostávajú spúšťaču. Po opustení kontextu sa ďalšie volania odmietnu. Pri skončení grantu, výpadku pracovníka, nekompatibilnom protokole alebo prekročení času sa postup zastaví. Obnova vyžaduje riadne miestne prihlásenie a registráciu.

V tomto kontexte môže volajúci ručne prečítať jednu schválenú správu, potvrdiť jej príjem a zaznamenať dodanú odpoveď. Každú operáciu overuje databáza pracovníka. Na prijatie živej skúšky treba spätne porovnať pracovnú reláciu, projekt, vlákno, spojenie a ID prečítanej správy. Pôvodný vlastník cez `POST /manager-message` s `action=team_targets` musí po potvrdení vidieť doručenku konkrétneho spojenia a úlohy. Po odpovedi musí aj po opätovnom otvorení vidieť odpoveď pri tej istej správe. Táto integrácia nevydáva súhlas na prenos obsahu, nespúšťa Claude a nepridáva ho do katalógu poskytovateľov.

## Samostatný príklad aplikácie poskytovateľa

Nasledujúci príklad predpokladá vlastný spôsob registrácie. Volanie `register_peer(bridge.peer)` nepatrí k uvedenému registrátoru pre autentifikovaný lokálny štart Claude.

Linka doručí ručne adresované správy vlastníka jednému spojeniu poskytovateľa a odpoveď aplikácie
vráti cez most bežných správ (`addressed_message_bridge.py`, nástroje `bridge_read`, `bridge_ack`,
`bridge_reply`). Spojenie je poskytovateľ + spôsob prihlásenia + poradie účtu + manažérska úroveň.
Nikde sa neposudzuje, čí alebo aký účet je prihlásený.

```python
from bridge_link import BridgeStdio
from provider_application import Connection, ProviderApplication
from provider_bridge import ProviderLink
from provider_bridge_catalog import PROVIDERS

bridge = BridgeStdio(
    [python, "-I", ".../addressed_message_bridge.py", "--connection-id", connection_id],
    env={"NEXUS_LEASE_SESSION": session_id, "PATH": "/usr/bin:/bin", "PYTHONPATH": foundation},
    session_id=session_id, connection_id=connection_id,
)
register_peer(bridge.peer)          # registrátor zapíše bridge_live_peer (pozri kontrakt mosta)
connection = Connection(connection_id, "grok", login_method, account_number, manager_level)
application = ProviderApplication(PROVIDERS["grok"], connection, owner_state,
                                  get_api_key=read_key_from_vault)
ProviderLink(bridge, application).run(shutdown_event)
```

Čo dodá jadro a spúšťač:

- pracovnú reláciu (`NEXUS_LEASE_SESSION`) a UUID spojenia, pre ktoré je relácia schválená;
- registráciu procesu mosta: `BridgeStdio` prečíta zo súkromného stderr dieťaťa riadok
  `bridge_peer <DB id> <inkarnácia>` a vystaví ho v `bridge.peer`; registrátor ho overí a zapíše;
- stavový adresár vlastníka na trvalom úložisku (nie `/run`, nie `/dev/shm`), ten istý po reštarte;
- pri režime API funkciu `read_key_from_vault(connection)`, ktorá vráti kľúč z trezoru Nexusu len
  pre aktuálne volanie; kľúč ide len do prostredia procesu aplikácie, nikdy do argumentov, logu,
  stavu ani odpovede.

Poradie jedného kroku: `bridge_read` (jedna správa a kurzor `<relácia>:<poradie>`) → `bridge_ack` →
spustenie aplikácie → `bridge_reply` → uloženie kurzora. Kurzor sa ukladá až po prijatí odpovede.
Odpoveď aplikácie sa pred odoslaním uloží do `provider-bridge/<connection_id>/state.json` (0600),
takže opakovanie po výpadku pošle rovnaký text a nevznikne `bridge_reply_conflict`. Ak most už má
inú odpoveď, linka ju neprepíše, zapíše `reply_conflict` a ide ďalej. Nová relácia začína od `"0"`
(most nové relácii staré správy nepreberá). Chyba aplikácie sa vráti ako pevný kód
(`provider_failed`, `provider_timeout`, `provider_output_too_large`, `provider_invalid_output` …),
nikdy ako jej výstup. Kroky jedného spojenia bežia pod zámkom profilu, dva pracovníky teda aplikáciu
pre jednu správu nespustia dvakrát. Pri `bridge_channel` (proces mosta skončil) `run()` skončí
výnimkou a spúšťač založí novú schválenú reláciu.

Profily sú v `providers/<poskytovateľ>/<poradie>/<spôsob>/` s právami 0700. Inštaláciu schválenú
vlastníkom rieši existujúci katalóg (`provider_prepare.request_install("grok")`). Prihlásenie
predplatného `application.login(on_output)` posiela výzvu aplikácie do rozhrania vlastníka;
výstup aplikácie sa nevypisuje do logu. `application.check_login()` overí prístup krátkou
požiadavkou (môže čerpať limit).

| Aplikácia | Kľúč API | Predplatné | Profil v stavovom adresári vlastníka | Vstup správy | Čo ešte overiť |
|---|---|---|---|---|---|
| Grok Build 1.0.98 | `api` cez `XAI_API_KEY` | `subscription` cez `login --device-auth` | `providers/grok/<poradie>/<spôsob>/.grok` | Súkromný súbor cez `--prompt-file` | Doterajšia skúška vstupu zo súboru prebehla na verzii 1.0.77. |
| Qwen Code 0.29.2 | `api` cez `OPENAI_API_KEY` pre QwenCloud International Standard | Plus/Pro používa prihlasovanie cez lokálnu službu CLI, ktorú most nesprístupňuje. Token Plan a ostatné regióny táto položka nepokrýva. | `providers/qwen/<poradie>/api/.qwen` | stdin. Argument `-p` obsahuje pevnú inštrukciu. | Overiť dostupnosť modelu `qwen3.8-max` pre túto trasu API a formát odpovede JSON cez most. |
| DeepSeek Harness 0.2.2-rc.5 | `api` cez `DEEPSEEK_API_KEY` | Iba prístup cez API | `providers/deepseek/<poradie>/api/.dsh` | stdin cez `-` | Overiť cez most jedno dokončené kolo modelu `deepseek-flash` s prázdnou ponukou nástrojov odosielanou modelu. |
| Kimi Code 2.8.1 (nezaradený) | Natívny adaptér číta kľúč z `NEXUS_KIMI_KEY`. | Natívne prihlásenie zariadenia cez `login --region global`. | Bez profilu mosta | V tejto verzii je doložené iba `-p <text>`. | Overiť stdin alebo vstup zo súboru s obmedzeným jednokrokovým agentom. Prihlásenie zariadenia aj kolá musia používať zámok toho istého profilu pre rotujúci obnovovací token. |
| Mistral Vibe 3.2.0 (nezaradený) | CLI podporuje `MISTRAL_API_KEY`. | Natívny sprievodca `--setup` ponúka prihlásenie cez prehliadač. | Bez profilu mosta | V natívnej skúške stdin cez `-p` bez textu | Aj obmedzený agent ponúkal sedem nástrojov a vykonal vyhľadanie v internom katalógu. Overiť prázdnu ponuku nástrojov odosielanú modelu a jediné textové kolo bez vykonania nástroja. |

Ďalšie opisy pridaj do `PROVIDERS` po overení nainštalovanej verzie aplikácie. Šablóna argv
správu nikdy nenesie: používa `{prompt_file}` (správa v súbore 0600 v súkromnom priečinku ťahu) alebo
nastaví `prompt_stdin` (správa na štandardnom vstupe); `{prompt}` sa odmietne kódom
`provider_prompt_in_argv`. Cesty ku konfigurácii môžu použiť `{profile}` a šablóna obnovenia
môže použiť `{provider_session_id}`.

Skúšky bez siete a databázy:

```
python3 -B tools/test_bridge_link.py        # kontrakt mosta: pamäť aj proces po stdio
python3 -B tools/test_provider_bridge.py    # linka s falošnými aplikáciami poskytovateľov
```

Text správy sa v zozname procesov nikdy neobjaví: `/proc` na referenčnom uzle nemá `hidepid` (overené
7. 12. 2026), preto argv správu niesť nesmie.
