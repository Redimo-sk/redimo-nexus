# Potvrdenka výsledku v prvom rozhovore

**Rozsah B1.1.** Potvrdené prevzatie a potvrdená odpoveď sú dva odlišné výsledky. Ak proces skončil bez doloženej odpovede, po F5 zostane posledný preukázaný stav „Prevzaté“. Lokálny záznam pokusu bráni opätovnému volaniu pri neistote. B1.1 nemení tvar produkčného HTTP rozhrania. Staršiu textovú odpoveď bez dôkazu o jej pôvode nemožno spätne preklasifikovať podľa jej obsahu.

## Navrhovaný doplnok pre vydanie C

Rozhranie 2 má použiť existujúci vlastnícky `POST /manager-message` s akciou `team_targets` pre konkrétne `thread` a `message`. Odpoveď obsahuje `delivery_receipts` podľa poskytovateľa. Prvok zoznamu môže v C voliteľne niesť nasledujúci typovaný výsledok. Mená polí nižšie sú návrh pre integráciu. Na B1.1 ich klient nesmie vyžadovať.

| Hodnota navrhovaného poľa `outcome.kind` | Dôkaz | Zobrazenie |
|---|---|---|
| `failed` | Daný pokus skončil preukázanou chybou. Keď sa účinok už začatého volania nedá zistiť, použije sa `unknown`. | Chyba. Bez modelovej odpovede. |
| `unknown` | Zámer volania bol uložený a výsledok sa nepodarilo potvrdiť. Samotné plynutie času alebo zavretie karty tento dôkaz nenahrádza. | Výsledok je neurčitý. Bez automatického opakovania. |
| pole chýba | Platí pôvodná potvrdenka. `received` dokladá prevzatie. `answered` vyžaduje doloženú neprázdnu odpoveď toho istého prijímateľa. | Prevzaté alebo Agent odpovedal podľa skutočnej potvrdenky. |

Server má k výsledku priradiť rovnaký rozhovor, správu, identitu príjemcu, konkrétne spojenie aj konkrétny pokus. Projekcia musí rešpektovať pôvodný projekt, reláciu a generáciu spojenia. Čas zaznamenania môže vrátiť iba vtedy, ak bol skutočne uložený. Pri zmene cieľa, chýbajúcej väzbe alebo oneskorenej odpovedi pre iný rozhovor sa zobrazenie nesmie zmeniť.

Záporná potvrdenka obsahuje iba typ a potrebné identifikátory. Neobsahuje odpoveď, výstup aplikácie, text výnimky, prihlasovacie údaje ani pôvodnú správu. Text vyzerajúci ako chybový kód môže byť platná odpoveď. Rozhoduje zdroj a typ potvrdenky. Pracovné označenie „pracuje“ vyžaduje vlastný aktuálny signál.

Na dnes neexistuje serverom uložená typovaná potvrdenka o chybe pre tento most. V C ju musí zapísať už oprávnená cesta pre rovnaký pokus a vlastnícky pohľad ju musí v tom istom rozsahu sprístupniť. Rozšírenie nesmie zaviesť nový účet, grant, prístup z prehliadača k súborom pracovníka ani odvodzovanie zo všeobecných logov. Dovtedy je správne zobrazovať posledné doložené prevzatie. Po nasadení v C patrí k prijatiu jedna skúška oboch záporných stavov, zhodného textu skutočnej odpovede a návratu po F5.
