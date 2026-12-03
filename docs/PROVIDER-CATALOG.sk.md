# Oficiálne aplikácie poskytovateľov L0+

Vlastník si vyberá poskytovateľa, jeho oficiálnu aplikáciu alebo schválené SDK Cerebras a spôsob účtovania. Nexus môže zobraziť „pripojené“ až po overení relácie v tejto aplikácii na danom uzle. Samostatný účet v API, odpoveď katalógu modelov ani prítomnosť programu na disku túto podmienku nespĺňajú.

## Ako sprievodca číta katalóg

Verejný súbor `foundation/provider-access.json` mapuje stabilné DB identifikátory na oficiálne návody a režimy účtu. Každá metóda obsahuje typ fakturácie, spôsob autorizácie, krok používateľa a zdroj. Len kombinácia neprázdneho `nexus_mode`, rovnakého režimu v odpovedi servera a overenej aplikácie na uzle umožňuje pripojenie. Návod pre osobnú aplikáciu či cloud otvorí dokumentáciu. Ukážkový príkaz si používateľ môže prečítať. Inštalačnú voľbu v poli `install_flag` vynucuje samostatná lokálna brána.

## Čo môže prevziať prvé zadanie

Katalóg tohto vydania obsahuje 10 poskytovateľov a 30 spôsobov prístupu. Pre 19 spôsobov existuje cesta na odoslanie schváleného zadania. Zvyšných 11 poskytuje návod na osobné použitie, inú oblasť alebo hosťovanú službu. Všetky čísla opisujú možnosti balíka. Pripravenosť konkrétneho účtu ukáže až pripojenie na vybranom uzle.

| Poskytovateľ | Cez Nexus po pripojení účtu | Samostatný postup u výrobcu |
|---|---|---|
| OpenAI | Codex cez účet ChatGPT alebo OpenAI API | — |
| Anthropic | Claude Code cez Anthropic Console API | Osobný Claude, Amazon Bedrock, Microsoft Foundry, Claude Platform on AWS |
| Qwen | Účet Qwen Plus/Pro, štandardné API alebo Token Plan v regióne International a Čína | — |
| xAI | Grok Build cez kód zariadenia alebo xAI API | Osobné prihlásenie Grok Build v prehliadači, Cloud Agents |
| Meta | Muse Code cez účet s overeným nárokom alebo Meta API | — |
| Mistral | Mistral Agents CLI cez účtované API | Vibe cez osobný účet alebo API |
| DeepSeek | DeepSeek Harness cez API | — |
| Moonshot AI | Kimi Code cez kód zariadenia alebo členský kľúč, Moonshot Open Platform cez API | — |
| Groq | Groq MCP cez účtované API | GroqCloud pre vývojárov, osobný Groq Code CLI |
| Cerebras | Oficiálne Python SDK cez účtované API | Predplatné Cerebras Code |

Pri hosťovaných službách sa otvára návod výrobcu. Samostatnú miestnu aplikáciu možno pripraviť pri tej metóde, ktorá ju skutočne používa. Návrh cez **Chýba poskytovateľ?** uloží požiadavku na overenie konektora. Na použitie nového poskytovateľa treba pridať a overiť jeho vlastnú aplikáciu a pripojiť účet. [Grok Cloud Agents](https://docs.grok.com/build/agents-window/cloud-agent), [GroqCloud](https://console.groq.com/docs/quickstart), [Cerebras Code](https://www.cerebras.ai/code)

## OpenAI a Anthropic v inštalátore

| Poskytovateľ | Aplikácia | Prihlásenie v Nexuse |
|---|---|---|
| OpenAI | Inštalátor overí distribúciu Codex CLI. Prihlasovanie a vykonanie zadania zabezpečuje táto binárka. | Predplatné ChatGPT cez potvrdenie zariadenia v prehliadači alebo vlastná API fakturácia. Režimy používajú oddelené relácie. Pri výslovnom pripojení API sa vykoná krátka platená skúška zvoleného modelu cez Codex. [Oficiálny protokol OpenAI](https://developers.openai.com/codex/app-server/) |
| Anthropic | Bežný inštalátor predvolene stiahne oficiálny Claude Code. Voľbu môže vlastník vypnúť. Pred spustením sa kontroluje podpis výrobcu, odtlačok Linux binárky a jej verzia. | Kľúč Anthropic Console sa odovzdá procesu Claude Code. Krátka platená skúška overí, či zvolený model odpovedá. [Dokumentácia Claude Code](https://code.claude.com/docs/en/headless) |

Claude Code má aj samostatný osobný prihlasovací postup cez účet Claude a podnikové postupy Amazon Bedrock, Claude Platform on AWS a Microsoft Foundry. Každý mieri na vlastnú identitu a fakturáciu. Sprievodca otvorí príslušný návod výrobcu. Osobné prihlásenie v CLI zostane osobným prihlásením. Pre konkrétny účet a použitie treba zohľadniť príslušné podmienky. [Autentifikácia Claude Code](https://code.claude.com/docs/en/authentication), [Amazon Bedrock](https://code.claude.com/docs/en/amazon-bedrock), [Claude Platform on AWS](https://code.claude.com/docs/en/claude-platform-on-aws), [Microsoft Foundry](https://code.claude.com/docs/en/microsoft-foundry), [podmienky Claude Code](https://code.claude.com/docs/en/legal-and-compliance), [spotrebiteľské podmienky](https://www.anthropic.com/legal/consumer-terms), [obchodné podmienky](https://www.anthropic.com/legal/commercial-terms).

### Osobný a pracovný účet v oficiálnom Claude Code

Pre vlastnú reláciu v prvom rozhovore zvoľ **Osobný alebo pracovný účet Claude (Claude Code)**. Vo Windows otvor `Open-ClaudeCode.vbs` z overeného balíka. Spúšťač použije osobný prístup SSH k vybranému Ubuntu a otvorí pôvodnú aplikáciu. Na miestnej konzole Ubuntu alebo v už otvorenej relácii SSH použi `bash /opt/redimo-nexus/current/claude-personal.sh`. Pri účte Team alebo Enterprise použi pozvanie svojej organizácie a jej spôsob prihlásenia. Účet skontroluješ cez `/status`, využitie cez `/usage`. Dočasný miestny profil sa po skončení relácie odstráni. [Prihlásenie do Claude Code](https://code.claude.com/docs/en/authentication)

Ak tvoj účet podporuje Remote Control, v tej istej relácii zadaj `/remote-control` a otvor adresu, ktorú vydá Claude Code. Používateľ môže v rozhraní Anthropic zadávať svoje úlohy aj čítať odpovede počas behu programu na serveri. Nexus na odovzdanie schváleného prvého zadania zo svojej webovej aplikácie zatiaľ podporuje Anthropic Console API. Pri účtoch so spotrebiteľským plánom Anthropic obmedzuje smerovanie úloh aplikáciou tretej strany v mene zákazníka. [Remote Control](https://code.claude.com/docs/en/remote-control) · [Podmienky a prihlasovanie](https://code.claude.com/docs/en/legal-and-compliance)

Oficiálne rozhranie **Channels** podporuje obojsmerné správy v otvorenej natívnej relácii. V skúšobnej prevádzke výrobcu rozhoduje zoznam schválených kanálov. Správca Team alebo Enterprise môže povoliť vlastný organizačný plugin a používateľ ho zapína pre konkrétnu reláciu. V tomto vydaní Nexus samostatný kanál nedodáva. [Podporované kanály a organizačné nastavenia](https://code.claude.com/docs/en/channels)

Pri vlastnom programovom spustení `claude -p` Anthropic rozlišuje prihlásenie plánom a prihlásenie API kľúčom. Kľúč má v tomto režime prednosť pred uloženým osobným loginom. Voľba `--bare` osobný login vynechá. Stav prihlásenia sám osebe neurčuje, či ďalšiu požiadavku pokryje kvóta plánu alebo povolené dokúpené kredity. [Programové použitie CLI](https://code.claude.com/docs/en/headless), [účtovanie podľa zvoleného prihlásenia](https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan), [dokúpené kredity](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans)

## Dostupnosť pre čistý mozog

Stav zdrojov z 2. decembra 2026. Účty a platby v skúškach zastupovali lokálne odpovede. Oprávnenie svojho účtu potvrdí vlastník až pri pripojení.

| Poskytovateľ | Voľba vlastníka v sprievodcovi | Čo sa pri nej overuje |
|---|---|---|
| Meta · Muse Code | Kód zariadenia v prehliadači alebo API kľúč. | Osobný účet potrebuje pred úlohou kladný výsledok natívnej kontroly plateného oprávnenia. Prehliadač môže byť na notebooku. [Prihlásenie Muse Code](https://dev.meta.ai/docs/muse-code/auth) |
| Qwen · Qwen Code | Plus/Pro sa prihlasuje v prehliadači. Pre QwenCloud vyber región svojho účtu a buď štandardný API kľúč účtovaný podľa spotreby, alebo kľúč Token Plan (`sk-sp-`) čerpajúci kredity predplatného. | Overovací krok aj schválené zadanie použijú zvolenú trasu. Pri zamietnutí overenia skontroluj región, plán a dostupnosť modelu vo svojom účte. [International](https://docs.qwencloud.com/developer-guides/administration/api-keys), [Čína](https://platform.qianwenai.com/docs/developer-guides/administration/api-keys) |
| xAI · Grok Build | Schválenie kódu zariadenia alebo API kľúč. | Pri jednorazovej úlohe môže Grok použiť ten istý model aj na pomenovanie relácie. To môže zvýšiť spotrebu. [Grok Build](https://docs.grok.com/build/overview) |
| Mistral · Vibe | Po osobnej inštalácii spusti v termináli na serveri `/opt/redimo-nexus/providers/mistral-vibe-3.2.0/bin/vibe --setup`. | Pri skúške 3.2.0 štyri profily vrátane pomenovaného agenta s pravidlami never naďalej posielali modelu sedem definícií nástrojov. Pomenovaný agent aj pri výslovnom zákaze vykonal vyhľadanie v internom katalógu nástrojov. Úlohy L0+ zostávajú zablokované. [Vibe 3.2.0](https://github.com/mistralai/mistral-vibe/releases/tag/v3.2.0) |
| DeepSeek · Harness | Vlastný kľúč platformy DeepSeek. Inštalácia zaberá približne 1,3 GiB. | V izolovanej skúške skutočný headless klient zavolal deepseek-flash raz na kontrolu a raz pre schválený migračný plán. Ponuka nástrojov bola prázdna. Limity výstupu boli 64 a 2048 tokenov. Zamietnutý kľúč aj odhlásenie zabránili ďalšej práci. [DeepSeek Harness](https://www.deepseek.com/en/harness/), [headless profil](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/headless/README.md) |
| Moonshot AI · Kimi Code CLI | Členský účet Kimi Code cez kód zariadenia, členský kľúč Kimi Code alebo API kľúč Moonshot Open Platform. | Prvé dve možnosti čerpajú členskú kvótu. Tretia používa spotrebnú fakturáciu Moonshot. [Členstvo Kimi Code](https://www.kimi.com/code/docs/en/kimi-code/faq.html), [profily klienta](https://www.kimi.com/code/docs/en/kimi-code-cli/configuration/providers.html) |
| GroqCloud · Groq Code CLI | Po osobnej inštalácii spusti v termináli na serveri `/opt/redimo-nexus-groq/1.0.2/groq`, potom v aplikácii zadaj `/login`. | Publikovaný referenčný klient neposkytol overenú cestu pre jednorazovú úlohu L0+. [Referenčná aplikácia tímu Groq](https://github.com/build-with-groq/groq-code-cli) |
| Cerebras · oficiálne Python SDK | Kľúč z Cerebras Cloud a model dostupný pre účet. | Schválená výnimka pre Cerebras používa oficiálny SDK klient a vlastný API účet. Dokumentovaným príkladom je gpt-oss-120b. Krátka skúška modelu môže byť účtovaná. Cerebras Code má samostatné predplatné. [Oficiálny SDK klient](https://github.com/Cerebras/cerebras-cloud-sdk-python), [katalóg modelov](https://inference-docs.cerebras.ai/models/overview), [Cerebras Code](https://www.cerebras.ai/code) |

Pri Groq a Mistral sa dostupnosť overuje pre zvolený spôsob prístupu. Osobné CLI si ponechá vlastnú inštaláciu. Ak vydanie obsahuje Groq MCP alebo Mistral Agents CLI, vyber jeho účtované API a potvrď inštaláciu na uzle. Program sa stiahne samostatne. Pripojenie vlastného API účtu a prípadné účtované overenie potvrdíš v ďalšom kroku.

## Podmienky aktivácie

1. Overiť pôvod aplikácie, presnú verziu a odtlačok distribuovaného balíka. Inštaláciu spustí výber vlastníka.
2. Zo spárovaného notebooku prihlásiť účet podporovaným spôsobom výrobcu a overiť reláciu na správnom uzle. Pri strate alebo odhlásení účtu Nexus zruší pripravenosť. Každý spôsob fakturácie vyžaduje samostatnú voľbu.
3. Na prvé zadanie použiť prázdny pracovný adresár bez projektov, obmedzené oprávnenia a výlučne službu vybraného výrobcu. Cez náhľad ukázať presný text odosielaný po schválení vlastníkom.
4. Overiť skutočnú textovú odpoveď, zamietnutie, vypršanie prihlásenia, prerušenie a opakovanie bez dvojitého odoslania. Používateľ môže počas výpadku zvoliť inú aplikáciu výslovne.
5. Pri aktualizácii zachovať pôvodné ID poskytovateľa, spôsob prístupu a históriu rozhovorov. Historický záznam nezakladá živé pripojenie. Google je mimo výberu L0+ v tejto distribúcii.
