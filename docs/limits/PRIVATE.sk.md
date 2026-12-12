# Súkromný prehľad limitov pre Konzolu R6d

Vstupom je lokálna relácia držiteľa, jeho súhlas a aktívny výber prvej konverzácie. Prehliadač nedodáva ID účtu, vlákna alebo spojenia. GET /owner-limits používa rovnakú ochranu vlastníka ako GET /owner-overview a vracia odpoveď bez ukladania do vyrovnávacej pamäte. Všeobecný prehľad naďalej odmieta registračné údaje. Pri chybe súkromného vstupu sa údaje z iného profilu nedosadzujú.

## Rozhranie pre producenta

Konzola môže pri zostavovaní svojej inštancie priradiť dôveryhodnú funkciu do `onboarding.dispatch.owner_card_sources[(provider, mode, method)]`. Kód je súčasťou posúdenej inštalácie. Rozhranie nepozná vzdialenú registráciu ani načítanie zásuvných modulov podľa vstupu používateľa.

```python
def read(selection):
    # Funkcie resolve a current tu zastupujú existujúcu autorizáciu poskytovateľa.
    grant = resolve(selection)
    if grant is None:
        return selection, []
    result = grant.limits_v3()
    if not current(selection, grant):
        return selection, []
    return selection, result["services"]
```

- Nezmeniteľný objekt Selection obsahuje uid, thread, provider, connection, generation, seat, agent, mode, method. Oprávnenie musí preukázať presnú zhodu. Posledná kontrola výberu používa ďalšie čítanie s izoláciou READ COMMITTED.
- Pri odvolaní vrátiť prázdny zoznam. Ak je pripojenie platné, ale meranie chýba, vrátiť pripojenú službu s oknom unknown a skutočným dôvodom. Do neznámeho okna nevkladať nulu.
- Každá služba má provider_id, connection_id, service_id, access_mode, connection_label, service_label, connection_state, windows a voliteľný context podľa provider-limits-v3.schema.json. Generácia na službe je číslo spojenia Nexusu. UUID privátneho profilu a poradové číslo účtu K9 sa overujú osobitne. Účtový e-mail patrí výlučne do oprávneného context.registration_account.label.
- Účet, cenu a ručné resety posiela výhradne príslušný zdroj podľa SUBSCRIPTIONS.sk.md. Čas merania a koniec platnosti sú povinné pri nameranom okne. Zostatok bez jednotky sa nepreberá. Rozsah účtu sa nededí podľa rovnakého mena.
- Konzola poskytne `owner_subscription_groups(tuple_of_selections)` pri dôkaze spoločného predplatného. Výstupom je zoznam objektov subscriptions podľa v3. Zhodovať sa musí účet, úplná adresa služby, členovia aj agenti. Bez dôkazu sa spoločné okno odstráni. API zostáva samostatné.
- Pri režime Codex chatgpt_device sa volá existujúci holder_quota iba pre dané spojenie. Cesta nepoužíva spoločný profil. Rozšírený súkromný vstup zapojí Konzola cez `owner_limit_cards.codex_private(resolve)`. Resolver musí vrátiť ten istý oprávnený objekt s profiles, owner, profile_generation, resolve_visible, resolve_active a record_if_current. Toto je cesta pre registráciu a ručné resety, keď ich vydá účet. Samotné časové okná staršieho launchera ich nedokladajú.
- Meta meta_device používa už otvorený handle pre presné spojenie bez vytvorenia relácie. Pre držiteľa K7 má prednosť dôveryhodný `owner_meta_link` s pôvodnou dvojicou Selection a current_link z meta_bridge. Grok používa vlastnú súkromnú projekciu nad zhodným meraním. Claude používa vybrané terminálové spojenie držiteľa.
- K9 používa iba action=list. Porovnáva aktívne väzby pred a po spracovaní. Stav ready dokladá použiteľný účet K9. Mechanizmus nevyvolá verify, prihlásenie ani prompt. Alias K9 je iba názov spojenia. Ak je dostupný target, musí sedieť ID agenta a generácia spojenia. Pri Gemini sa preberá projekcia z gemini_limits.
- Ďalšie pripojené služby používajú svoje oprávnené výstupy alebo doložené merania z owner_readiness_windows. Výnimkou je spoločný profil Codexu. Pri nejasnom pôvode sa jeho okná nepoužijú. Prázdny zoznam spojení ostáva prázdny.
- GET /owner-limits/scope overuje aktuálne oprávnenie a výber bez čítania kvót. Karta pri zmene výberu, chybe, odpojení pohľadu a skrytí stránky odstráni súkromné dáta. Kontrola viditeľnej stránky prebieha každých 12 sekúnd. Lokálne zobrazenie má platnosť najviac 120 sekúnd a jednotlivé merania môžu vypršať skôr. Nové potvrdenie môže pri konci platnosti obnoviť otvorenú kartu. Vzdialené odvolanie sa prejaví pri ďalšom overení.

## Postup overenia

V schválenej izolovanej inštalácii otvoriť Studio → Prehľad ekosystému → Obnoviť stav. Použiť už vybrané a oprávnené spojenie. Overiť zhodu konkrétneho účtu a okien s poskytovateľom, prepnúť výber, overiť odstránenie predošlého účtu a následne odvolanie. Pri API sa overuje rovnaký projekt a model. Pri chýbajúcom doklade strhnutia musí zostať dátum platby neznámy. Osobné pripojenie na VM119 vykonáva držiteľ až po signále Nasadzovania.
