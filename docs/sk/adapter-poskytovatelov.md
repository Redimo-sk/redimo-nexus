# Zmluva adaptéra poskytovateľov

*English: [../provider-adapter.md](../provider-adapter.md)*

`foundation/provider_adapter.py` dáva natívnym modulom poskytovateľov v tomto vydaní jedno
rozhranie. Len deleguje. Sám nič neinštaluje, neprihlasuje a nedrží žiadnu reláciu.
`l0_catalog.API_APPS`, `SUBSCRIPTION_APPS` a `METHOD_APPS` ostávajú registrami a
`provider_prepare` ostáva jediným inštalátorom. Základ adaptér zatiaľ nikde nevolá. Miesta na
prepojenie sú na konci.

`ProviderContract` je `typing.Protocol`, ktorý menuje jedenásť operácií a `capabilities()`.
`ProviderAdapter` je jeho jediná implementácia a `adapter(key)` ju vráti pre každý z desiatich
kľúčov z `provider-access.json`.

```python
import provider_adapter as pa
grok = pa.adapter("grok")
pa.capabilities("grok")                      # čo kód naozaj vie, podľa režimu
grok.install_status()                        # {"state": "not_installed", "native": "available"}
grok.request_install(install_consent=True)   # požiada provider_prepare
grok.login_begin("grok_device")              # výzva z grok_account.begin, bez zmeny
grok.login_status("grok_device")             # {"state": "login_pending", "ready": False, "native": "pending"}
grok.send(brief, "subscription")             # grok_account.plan(brief)
grok.limits("subscription")                  # {"status": "unknown", "reason": "no_native_measurement", ...}
```

## Režimy

| Režim | Spôsoby prístupu z `provider-access.json` | Čo Nexus vie |
|---|---|---|
| `subscription`, `api` | `nexus_mode` má túto hodnotu | všetko, čo označuje tabuľka nižšie |
| `interactive` | bez `nexus_mode`, tok `browser`, `device_code` alebo `api_key` | nainštalovať oficiálnu aplikáciu a povedať, že je nainštalovaná. Vlastník sa prihlasuje a pracuje vo vlastnom termináli. `send` nie je podporené |
| žiadny | tok `hosted_app`, `hosted_service` alebo `cloud_identity` | nič. Tieto spôsoby sú len návody a každá operácia ich odmietne s `guide_only_method` |

## Operácie

| Operácia | Deleguje na | Výsledok |
|---|---|---|
| `application(method=None)` | `l0_catalog.application` | `{"title", "installed", "modes"}` |
| `install_status(method=None)` | `provider_prepare.status` | `{"state", "native"}` |
| `request_install(method=None, *, install_consent)` | `provider_prepare.request_install` | `{"state", "native"}`. Bez `install_consent is True` odmietne. Nainštalovanú aplikáciu znova nežiada |
| `login_begin(method)` | `begin()` v `codex_adapter`, `grok_account`, `qwen_subscription`, `meta_subscription`, `kimi_native` | výzva modulu bez zmeny |
| `login_status(method, *, confirmed=None)` | `login_state()`, `status()` alebo `ready()` | `{"state", "ready", "native"}` a `account_verified`, ak ho modul hlási |
| `probe(mode, method=None, *, credential, model, api_consent)` | `connect`, `connect_api` alebo `finish` | `{"state": "ready", "ready": True, "native": None}`. Je to odsúhlasená a prípadne účtovaná skúška modelu, ktorá pripojí spôsob s kľúčom. Prihlásenie účtom skúšku modelu nemá |
| `send(prompt, mode, method=None)` | `plan` | odpoveď modulu bez zmeny. Prijme len verejné prvé zadanie vydania, pozri nižšie |
| `reset_thread()` | nič | vždy `unsupported_operation`: každý `plan` je jedno oddelené kolo |
| `limits(mode="subscription", *, seat_id=None, connection_generation=None)` | `provider_observations.collect` | meranie so `status` `observed`, `unavailable` alebo `unknown` a s dôvodom `reason` |
| `disconnect(mode, method=None)` | `disconnect` | `{"state": "installed", "ready": False, "native": None}` |
| `uninstall()` | nič | vždy `unsupported_operation`: inštalátor nemá požiadavku na odstránenie |

Chýbajúci `method` sa určí pravidlom konzoly vlastníka. Qwen má predvolene `qwen_account` pre
`subscription` a `qwen_cloud_intl_standard` pre `api`. Inak sa vezme jediný spôsob režimu. Pri
viacerých spôsoboch volanie skončí chybou `select_access_method`.

`send` prijme text `onboarding.BRIEF` alebo text, ktorý potvrdí
`manager_bootstrap.is_public_brief`, a nič iné. Moduly Grok, Kimi, Qwen, DeepSeek, Cerebras,
Groq MCP a Mistral Agents toto obmedzenie uplatňujú samy. `plan` pri Codexe, Claude a Mete
prijme ľubovoľný text a obmedzenie tam pred volaním uplatňuje konzola (`Onboarding.deliver`).
Adaptér ho uplatní pre všetkých desať kľúčov skôr, než zavolá akýkoľvek modul.

## Čo kód dnes podporuje

`application`, `install_status` a `request_install` sú podporené v každom riadku nižšie.
`reset_thread` a `uninstall` nie sú podporené nikde. Poskytovateľ a režim, ktorý v tabuľke nie
je, nepodporuje nič.

| Poskytovateľ | Režim | Spôsoby | `login_begin` | `login_status` | `probe` | `send` | `disconnect` | `limits` |
|---|---|---|---|---|---|---|---|---|
| codex | subscription | `chatgpt_device` | áno | áno | nie | áno | áno | merané |
| codex | api | `openai_api` | nie | áno | áno | áno | áno | neznáme |
| claude | api | `anthropic_api` | nie | áno | áno | áno | áno | neznáme |
| claude | interactive | `claude_personal` | nie | nie | nie | nie | nie | neznáme |
| grok | subscription | `grok_device` | áno | áno | nie | áno | áno | neznáme |
| grok | api | `xai_api` | nie | áno | áno | áno | áno | neznáme |
| grok | interactive | `grok_browser` | nie | nie | nie | nie | nie | neznáme |
| qwen | subscription | `qwen_account`, `qwen_cloud_intl_token`, `qwen_cloud_cn_token` | `qwen_account` | áno | spôsoby token | áno | áno | neznáme |
| qwen | api | `qwen_cloud_intl_standard`, `qwen_cloud_cn_standard` | nie | áno | áno | áno | áno | neznáme |
| meta | subscription | `meta_device` | áno | áno | nie | áno | áno | merané |
| meta | api | `meta_api` | nie | áno | áno | áno | áno | neznáme |
| kimi | subscription | `kimi_device`, `kimi_membership_key` | `kimi_device` | áno | `kimi_membership_key` | áno | áno | neznáme |
| kimi | api | `moonshot_api` | nie | áno | áno | áno | áno | neznáme |
| deepseek | api | `deepseek_headless_api` | nie | áno | áno | áno | áno | neznáme |
| cerebras | api | `cerebras_sdk_api` | nie | áno | áno | áno | áno | neznáme |
| groq | api | `groq_mcp_api` | nie | áno | áno | áno | áno | neznáme |
| groq | interactive | `groq_reference_tui` | nie | nie | nie | nie | nie | neznáme |
| mistral | api | `mistral_agents_api` | nie | áno | áno | áno | áno | neznáme |
| mistral | interactive | `mistral_account`, `mistral_api` | nie | nie | nie | nie | nie | neznáme |

Riadky `api` pri groq a mistral existujú len vo vydaní, ktoré obsahuje `groq-chat`
a `mistral-chat`. Bez nich sú títo dvaja poskytovatelia len `interactive`.
`capabilities()` opisuje kód vydania. Či je aplikácia na tomto uzle nainštalovaná a prihlásená,
povie `install_status` a `login_status`.

## Stavy

| Zdroj | Hodnota modulu | Stav adaptéra |
|---|---|---|
| aplikácia je overená na disku | žiadna | `installed` |
| `provider_prepare.status`, `request_install` | `available` | `not_installed` |
| | `pending` | `install_pending` |
| | `failed` | `failed` |
| | `unavailable` | `unavailable` |
| `login_state` v `codex_adapter`, `grok_account`, `kimi_native`, `qwen_subscription`, `meta_subscription` | `idle` | `installed` |
| | `pending` | `login_pending` |
| | `ready` | `ready` |
| | `failed` | `failed` |
| | `expired` | `expired` |
| | `unverified` (Meta: prihlásený, platený nárok nepotvrdený) | `unverified` |
| `codex_adapter.login_state()` je `ready` a volajúci pošle `confirmed=False` | žiadna | `reconnect_required` |
| aplikácia chýba alebo režim neponúka | žiadna | `unavailable` |
| spôsob s kľúčom, z `ready()` | pravda, nepravda | `ready`, `installed` |
| každá iná hodnota | | `unknown` |

## Chyby

Každá chyba je `AdapterError` s pevným kódom `code`. `detail` je pevné slovo modulu malými
písmenami, napríklad `grok_call_failed`, alebo `None`. Voľný text modulu, cesty ani údaje účtu
sa do chyby nedostanú.

| Kód | Kedy |
|---|---|
| `unknown_provider` | kľúč nemá adaptér |
| `unsupported_operation` | vydanie pre tohto poskytovateľa a režim nemá implementáciu |
| `invalid_request` | neznámy režim alebo spôsob, chýba súhlas, kľúč alebo model, alebo hodnota, ktorú modul odmietol pred volaním |
| `application_unavailable` | aplikácia nie je nainštalovaná alebo režim neponúka |
| `task_not_allowed` | `send` dostal iné než verejné prvé zadanie |
| `not_connected` | `send` zlyhal a relácia už nie je pripravená |
| `already_connected` | `login_begin` zlyhal a účet je pripravený |
| `login_failed` | `login_begin` zlyhal inak |
| `provider_call_failed` | každé iné zlyhanie modulu |
| `catalogue_mismatch` | `check_catalogue()` našiel poskytovateľa bez adaptéra alebo spôsob s neznámym tokom |

Pevné kódy vyhadzujú moduly Grok a Cerebras, Groq MCP a Mistral Agents čiastočne, ostatné
voľný text. Adaptér preto medzi `not_connected` a `provider_call_failed` rozhoduje tak, že po
zlyhaní raz prečíta pripravenosť.

## Limity a predplatné Grok

`limits()` deleguje na `provider_observations.collect`. Ten meria predplatné Codex a predplatné
Meta. Všetko ostatné vráti `status: "unknown"`, `reason: "no_native_measurement"`
a `source: "external_monitor_required"`.

Predplatné Grok preto dnes bránou odoslania neprejde. Je to čítanie kódu:
- `readiness_personal_transition` dá každému osobnému miestu okrem predplatného Codex povinné
  okno `credits` (`foundation/agent-readiness.sql:285`). Meta dostane vlastné okná zo spúšťača
  vo `foundation/meta-readiness-windows.sql:16`.
- Rola konzoly vie zapísať natívne okná len pre Codex (`agent-readiness.sql:309-318`) a Meta
  (`meta-readiness-windows.sql:27`).
- Bez nahláseného okna skončí `agent_readiness._decision` na `quota_unknown`
  (`foundation/agent_readiness.py:111-113`) a manažérovi sa nedá nič odoslať.

Treba tri veci. Žiadna z nich tu nie je postavená a brána je bez zmeny.
1. Natívne meranie bez kola modelu. Oficiálna aplikácia má `grok usage --json`. Potrebuje službu
   aplikácie na pozadí a jej výstup treba najprv zaznamenať so skutočným účtom.
2. Pravidlo miesta pre `grok_device`, ktoré vymenuje okná z tohto merania, a cesta zápisu pre
   rolu konzoly, ako má Meta. Oboje patrí vlastníkovi schémy.
3. `provider_observations.collect` (riadok 42) a `AgentDispatch.refresh`
   (`foundation/agent_dispatch.py:194`) rozšírené aj mimo Codex a Meta. `capabilities()` potom
   pri Groku hlási `limits` a tabuľka `measured` v skúške dostane tretí riadok.

## Kde to základ prepojí

`foundation/provider_prepare.py`
- `APPS` (17-31) ostáva jediným zoznamom inštalátora. Ciele inštalácie adaptéra sú desať kľúčov
  a ciele `groq-chat` a `mistral-chat` z `METHOD_APPS`. Skúška overuje, že každý je v `APPS`.
- `status()` (59-76) a `request_install()` (79-92) sú dve volania za `install_status`
  a `request_install`. Zmenu nepotrebujú.
- `_install()` overuje cez `<modul>.<kontrola>()` (127, 148-150). Nechaj to tak. Adaptér
  importuje všetky natívne moduly a nemá bežať v rootovskom pracovníkovi.
- `serve()` (153-185) prijíma jednu pevnú požiadavku. `uninstall` tam potrebuje druhú. Dovtedy
  ho adaptér hlási ako nepodporené.

`foundation/agent_dispatch.py`
- `PROBED_API_METHODS` (25-29) hovorí, ktorý spôsob s kľúčom je skúška modelu. Adaptér hovorí to
  isté ako `probe` v `capabilities()`. Skúška overuje, že sa zhodujú.
- `AgentDispatch.confirm()` (159-166) rozhoduje, či bolo pripojenie skúškou modelu (`api_probe`,
  `qwen_probe`, riadok 164). Ten istý fakt znie: tok spôsobu je `api_key`.
- `AgentDispatch.refresh()` (176-227): riadok 191 `ready(provider, session.mode, session.method)`
  sa rovná `adapter(provider).login_status(session.method)["ready"]`. Riadky 194-195 menujú Codex
  a Meta a volajú `collect`. To je `capabilities(provider)[mode]["operations"]["limits"]`
  a `adapter(provider).limits(mode, seat_id=..., connection_generation=...)`.
- `AgentDispatch.maintain()` (229-277, volanie na 277) a `require()` (280-295, volanie na 286)
  používajú to isté spätné volanie `ready`.

`foundation/onboarding.py` drží reťaze, ktoré adaptér opakuje riadok po riadku
- `Onboarding.ready` (128-146): `ProviderAdapter._ready`.
- `invoke`: príprava (160-174) je `request_install`, stav (196-206) je `login_status`, odpojenie
  (218-230) je `disconnect`, prihlásenie (231-236) je `login_begin`, pripojenie (237-250) je `probe`.
- `deliver` (389-403) je `send`.

`foundation/manager_message.py:106` posiela vlastníkom schválený export priamo cez
`codex_adapter.plan`. `send` ho nepokrýva, pozri rozhodnutia.

## Skúšky

```
python3 -B tools/test_provider_adapter.py
```

20 skúšok bez účtu, siete a nainštalovanej aplikácie. Natívne funkcie sú nahradené, nič sa
nespúšťa. Pre všetkých desať kľúčov overujú:
- register sa rovná katalógu prístupov a nový kľúč, neznámy tok alebo trasu bez spôsobu
  `check_catalogue()` odmietne;
- `capabilities()` sa rovná `l0_catalog.application()`, `l0_catalog.catalogue()` a príznakom
  `subscription_mode` v `provider-catalog.sql`;
- každý stav prihlásenia, ktorý päť stavových modulov priraďuje, je namapovaný;
- pripravenosť sa pre každú trasu rovná `Onboarding.ready`;
- `login_begin`, `probe`, `send` a `disconnect` volajú presne ten modul a argumenty, ktoré volá konzola;
- `send` odmietne každý iný text skôr, než sa zavolá modul;
- nepodporené operácie vyhodia `UnsupportedOperation` a žiadneho modulu sa nedotknú;
- `limits` číta len tam, kde meranie existuje;
- import modulu nechá registre, funkcie aj odpovede `l0_catalog` bez zmeny;
- podpisy `ProviderContract` sa rovnajú podpisom `ProviderAdapter` a tabuľka „Čo kód dnes podporuje“
  sa v oboch jazykoch rovná `capabilities()`.

## Rozhodnutia pre vlastníka základu

1. **Skúška modelu po prihlásení účtom.** Nie je. Pripravenosť predplatného dáva `login_status`.
   Skúška by čerpala kvótu plánu.
2. **Správy manažérom.** `send` drží obmedzenie na prvé zadanie. Iný poskytovateľ môže dostať
   schválený export len cez druhý vstup s vlastným dôkazom schválenia.
3. **Odpojenie bez aplikácie.** `disconnect` odmietne, keď aplikácia chýba, rovnako ako konzola.
   Zmiznutá aplikácia si tak miestnu reláciu drží do reštartu.
4. **Spôsoby s cloudovou identitou.** Bedrock, Foundry a Claude Platform on AWS sú tu návody,
   nie `interactive`.
5. **Pevné kódy v moduloch.** S nimi netreba čítať pripravenosť po zlyhanom `send`.
6. **`PROBED_API_METHODS`.** Môže ostať tabuľkou alebo sa odvodiť z katalógu.
7. **Stavy konzoly.** `public_roster` má vlastné názvy (`unbound`, `busy`, `stale`). Opisujú
   odosielanie, nie aplikáciu, a tu sa nemapujú.
