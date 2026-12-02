# Oficiálne aplikácie poskytovateľov L0+

Vlastník si vyberá poskytovateľa, jeho oficiálnu aplikáciu a spôsob účtovania. Nexus môže zobraziť „pripojené“ až po overení relácie v tejto aplikácii na danom uzle. Samostatný účet v API, odpoveď katalógu modelov ani prítomnosť programu na disku túto podmienku nespĺňajú.

## OpenAI a Anthropic v inštalátore

| Poskytovateľ | Aplikácia | Prihlásenie v Nexuse |
|---|---|---|
| OpenAI | Inštalátor overí distribúciu Codex CLI. Prihlasovanie a vykonanie zadania zabezpečuje táto binárka. | Predplatné ChatGPT cez potvrdenie zariadenia v prehliadači alebo vlastná API fakturácia. Režimy používajú oddelené relácie. Pri výslovnom pripojení API sa vykoná krátka platená skúška zvoleného modelu cez Codex. [Oficiálny protokol OpenAI](https://developers.openai.com/codex/app-server/) |
| Anthropic | Voliteľný Claude Code. Pri inštalácii sa kontroluje podpis výrobcu, odtlačok Linux binárky a jej verzia. | Kľúč Anthropic Console sa odovzdá procesu Claude Code. Krátka platená skúška overí, či zvolený model odpovedá. [Dokumentácia Claude Code](https://code.claude.com/docs/en/headless) |

## Dostupnosť pre čistý mozog

Posúdené 2. decembra 2026 podľa verejnej dokumentácie výrobcov. Pre všetkých osem nižšie uvedených položiek zostáva aktivácia v Nexuse zablokovaná do integrácie a skúšky na Ubuntu Server 24.04 x86-64. Stĺpec „Prihlásenie“ opisuje možnosti výrobcu. Reálnu reláciu vlastníka ani prvú odpoveď tieto podklady nedokladajú.

| Poskytovateľ | Aplikácia výrobcu a jednorazová úloha | Prihlásenie a čo treba overiť pre Nexus |
|---|---|---|
| Meta | Muse Code. `muse exec` spustí zadanie, voľba `--json` vracia udalosti JSONL. | Interaktívne prihlásenie v prehliadači alebo vlastný kľúč Meta. Pri CI výrobca dokumentuje kľúč. Voliteľný inštalátor overuje linuxový artefakt 1.4.25-R9361.1. Na skutočnej binárke prešla výzva na párovanie a odmietnutie bez účtu. Aktivácia čaká na overenie autorizovanej relácie a textového režimu. [Muse Code](https://dev.meta.ai/docs/muse-code), [prihlásenie a účtovanie](https://dev.meta.ai/docs/muse-code/auth), [jednorazová úloha](https://dev.meta.ai/docs/muse-code/extending) |
| Qwen | Qwen Code, neinteraktívny režim `qwen -p`. | Výrobca rozlišuje predplatné účtu Qwen a QwenCloud. Serverový protokol opisuje prihlasovacie udalosti. Treba zvoliť konkrétny podporovaný tok a overiť, že relácia používa výlučne Qwen. [Režim bez terminálu](https://qwenlm.github.io/qwen-code-docs/en/users/features/headless/), [účty](https://github.com/QwenLM/qwen-code/blob/main/docs/users/configuration/auth.md), [serverový protokol](https://qwenlm.github.io/qwen-code-docs/en/developers/qwen-serve-protocol/) <!-- check-public: allow home-path (public paths in the Qwen documentation URLs) --> |
| Grok od xAI | Grok Build, `grok -p`. | `grok login --device-auth` je zdokumentovaný aj pre SSH. Overiť väzbu na vlastníka a zabrániť prechodu na iný spôsob fakturácie. [Aplikácia a párovanie](https://docs.grok.com/build/overview), [neinteraktívny režim](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/14-headless-mode.md) |
| Mistral | Mistral Vibe, `vibe --prompt` podporuje programové spracovanie výstupu. | Aplikácia podporuje prihlásenie cez prehliadač alebo kľúč. Pre mozog treba overiť schválenie z NB pri spustení aplikácie na serveri a výsledný účet. [Mistral Vibe CLI](https://docs.mistral.ai/vibe/code/cli), [programový režim](https://github.com/mistralai/mistral-vibe/blob/main/docs/programmatic-mode.md) |
| DeepSeek | DeepSeek Harness, oficiálny headless balík umožňuje vstup zo štandardného vstupu a výstup JSON. | Výrobca dokumentuje prístup cez kľúč. Headless štandardne vypína správu uložených poverení z GUI. Treba overiť povolený zdroj poverení, výlučné použitie DeepSeek a režim bez nástrojov. [DeepSeek Harness](https://www.deepseek.com/harness/en/), [headless profil](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md) |
| Kimi od Moonshot AI | Kimi Code CLI, jednorazový režim `kimi -p`, dostupný štruktúrovaný výstup. | `kimi login` podporuje schválenie kódu na druhom zariadení. Pred integráciou treba obmedziť oprávnenia nástrojov v automatizovanom režime. [Príkazy](https://www.kimi.com/code/docs/en/kimi-code-cli/reference/kimi-command), [prvé prihlásenie](https://www.kimi.ai/help/kimi-code/cli-getting-started) |
| GroqCloud | Groq opisuje napojenie na iné agentové aplikácie. Tím Groq zverejnil aj vzorový Groq Code CLI. | Z preskúmaných zdrojov nemáme potvrdený podporovaný produkt s párovaním a jednorazovou úlohou pre tento scenár. [Katalóg integrácií](https://console.groq.com/docs/coding-with-groq), [vzorový klient od tímu Groq](https://github.com/build-with-groq/groq-code-cli) |
| Cerebras | Cerebras Code poskytuje inferenciu pre podporované integrácie. Výrobca dokumentuje aj nástroj MCP pre iných klientov. | V preskúmaných zdrojoch chýba potvrdenie samostatnej agentovej aplikácie výrobcu s podporovaným prihlásením a neinteraktívnou úlohou. [Cerebras Code](https://inference-docs.cerebras.ai/resources/cerebras-code), [Cerebras Code MCP](https://inference-docs.cerebras.ai/integrations/code-mcp) |

## Podmienky aktivácie

1. Overiť pôvod aplikácie, presnú verziu a odtlačok distribuovaného balíka. Inštaláciu spustí výber vlastníka.
2. Zo spárovaného notebooku prihlásiť účet podporovaným spôsobom výrobcu a overiť reláciu na správnom uzle. Pri strate alebo odhlásení účtu Nexus zruší pripravenosť. Každý spôsob fakturácie vyžaduje samostatnú voľbu.
3. Na prvé zadanie použiť prázdny pracovný adresár bez projektov, obmedzené oprávnenia a výlučne službu vybraného výrobcu. Cez náhľad ukázať presný text odosielaný po schválení vlastníkom.
4. Overiť skutočnú textovú odpoveď, zamietnutie, vypršanie prihlásenia, prerušenie a opakovanie bez dvojitého odoslania. Používateľ môže počas výpadku zvoliť inú aplikáciu výslovne.
5. Pri aktualizácii zachovať pôvodné ID poskytovateľa, spôsob prístupu a históriu rozhovorov. Historický záznam nezakladá živé pripojenie. Google je mimo výberu L0+ v tejto distribúcii.
