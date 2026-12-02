# Rozširovanie katalógu L0+

Konzola s MariaDB používa zoznam povolených miest v databáze. Rozhranie číta pole l0_providers zo stavu vlastníka. Pri ukladaní histórie zostáva provider.id cudzím kľúčom. Výber účtu, názov autora modelu, spôsob fakturácie a živé pripojenie predstavujú odlišné údaje.

## Priame služby a overenie

| Miesto | Kto prevádzkuje API | Rozhranie |
|---|---|---|
| Meta | Meta Model API. Na tento účet sa vzťahuje dostupnosť tímu a regiónu. Distribúcia otvorených váh Llama je samostatná. | [API, autentifikácia a modely](https://dev.meta.ai/docs/api-reference), [parametre chatu](https://dev.meta.ai/docs/api-reference/chat-completions/schemas), [regionálna dostupnosť](https://dev.meta.ai/help/accounts-and-login/supported-countries) |
| Mistral | Mistral Studio, natívne API pre chat. | [Modely účtu](https://docs.mistral.ai/api/endpoint/models), [chat a kľúče](https://docs.mistral.ai/getting-started/quickstarts/studio/activate-and-generate-api-key) |
| DeepSeek | DeepSeek Platform. | [Katalóg](https://api-docs.deepseek.com/api/list-models/), [prístup a volanie](https://api-docs.deepseek.com/), [chat](https://api-docs.deepseek.com/api/create-chat-completion/) |
| Kimi | Medzinárodné API Moonshot AI. Čínska platforma a Kimi Code majú odlišné prístupy. | [Oficiálny návod](https://www.kimi.ai/resources/model-api), [overenie katalógu](https://forum.moonshot.ai/t/api-keys-return-401-invalid-authentication-after-successful-recharge/498) |
| Groq | GroqCloud prevádzkuje API a hosťuje modely rôznych autorov. Od xAI Grok je oddelený. | [API, autentifikácia, modely a chat](https://console.groq.com/docs/api-reference) |
| Cerebras | Cerebras Inference prevádzkuje API a hosťuje modely. | [Autentifikovaný katalóg organizácie](https://inference-docs.cerebras.ai/api-reference/models/list-models), [chat](https://inference-docs.cerebras.ai/api-reference/chat-completions) |

Pri rozšírení prever verejnú dokumentáciu poskytovateľa, určený spôsob autentifikácie, oddelenie bežného API od predplatného, presný hostiteľ, dostupnosť pre používateľov a ochranu dát. Do provider-catalog.sql doplň príslušné miesto a poradie. Pre pevné HTTPS pripojenie s kompatibilným protokolom doplň overeného hostiteľa, jeho verziu cesty a názov parametra výstupného limitu v DIRECT_CHAT v api_adapter.py. Neposkytuj všeobecné vstupné pole pre URL. Pri inom protokole pridaj samostatný adaptér. Otestuj odmietnutý kľúč, nedostupný model, preusmerovanie, explicitné odoslanie a opakovanie požiadavky s rovnakým ID.

Nové pripojenia používajú Bearer kľúč iba na danom HTTPS hostiteľovi. Volanie GET na autentifikovanom katalógu vyžaduje presnú zhodu ID. Až výslovné zadanie odošle POST do chatu. Používateľ musí mať API účet a dostupný model. Nastavenie Google ako poskytovateľa L0+ táto inštalácia nepodporuje. Spotrebiteľské prihlásenie Meta AI, voľné OpenAI-kompatibilné servery a lokálne váhy majú vlastný životný cyklus. Integrácia otvorených váh vyžaduje samostatný schválený miestny ovládač a prevádzkové testy.

## Aktualizácia existujúcej inštalácie

Pri kontrolovanej aktualizácii zálohuj databázu a over návrat. Pred spustením kódu novej konzoly aplikuj provider-catalog.sql, provider-mode.sql a notifications.sql na databázu s existujúcim prvým chatom a jeho historickými migráciami. Prvý skript dopĺňa chýbajúce provider riadky a nezmení ich existujúce ID. Druhý doplní historický spôsob prístupu len tam, kde chýba. Tretí nasmeruje upozornenia aj pre nové miesta. Čerstvá inštalácia používa poradie z init-owner-db.sh. Existujúci prepínač explicitného súhlasu s migráciou a lokálna autorizácia vlastníka platia aj po rozšírení katalógu.
