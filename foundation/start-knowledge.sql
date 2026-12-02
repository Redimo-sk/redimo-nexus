-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
USE nexus;
CREATE TABLE IF NOT EXISTS owner_handbook_topic (
    topic_key VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    topic_revision INT UNSIGNED NOT NULL,
    handbook_revision INT UNSIGNED NOT NULL REFERENCES owner_public_handbook(revision),
    sort_order SMALLINT UNSIGNED NOT NULL,
    kind ENUM('rule','available','partial','planned') NOT NULL,
    title VARCHAR(160) NOT NULL,
    guidance TEXT NOT NULL,
    PRIMARY KEY (topic_key,topic_revision)
) ENGINE=InnoDB DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_bin;

-- Historical revisions are immutable. Publish edits as new per-topic revisions.
INSERT INTO owner_handbook_topic(topic_key,topic_revision,handbook_revision,sort_order,kind,title,guidance) VALUES
('authority',1,1,10,'rule','Kto smie rozhodnúť','Vlastník ako CEO určuje cieľ, rozsah a akceptáciu. Predvolený návrh má tri miesta pre Claude, Codex a Qwen alebo Grok. Vlastník si môže zvoliť iné dostupné aplikácie. Začni s dostupnými správcami; požiadavky na schválenie úkonu platia aj pri neúplnej zostave. Pri prvom štarte vytvor iba zvolené roly L0+. Predlohy oddelení aktivuj až pre konkrétnu potrebu. Pred zásahom urč vlastníka zdroja, dotknuté údaje, potrebný súhlas a spôsob návratu. Tajomstvá patria do lokálneho trezora jednotlivých účtov; v pracovných agendách eviduj len referenciu. Samotné členstvo v L0+ neudeľuje neobmedzené technické oprávnenia.'),
('quorum',1,1,20,'rule','Hlasy pri zmene a havárii','Pre bežnú zmenu treba aspoň dva hlasy z troch. Pri závažnej zmene sa musia zhodnúť všetci traja, pri nezhode rozhoduje CEO. Keď po výpadku ostanú dvaja a oprava vyžaduje závažnú zmenu, obaja musia schváliť presne ten istý rozsah a návratový postup. Pri nezhode vec predlož CEO. Kým chýbajú potrebné hlasy, možno skúmať stav a pripraviť návrh. V protokole eviduj identitu rozhodujúcich, odtlačok verzie, hlasy a výsledok. Automatické vynucovanie kvóra pre všetky systémové zásahy je plánované.'),
('recovery',1,1,30,'rule','Schválenie obnovy a straty údajov','Pred zmenou zaznamenaj pôvodný stav a over návrat. Pred obnovou porovnaj potvrdené pracovné zápisy a opíš presný rozsah možnej straty, možnosti záchrany a neistotu. Definitívnu stratu potvrdených údajov smie prijať iba CEO po oboznámení s dopadom. Uchovaj dôkaz jeho rozhodnutia pred samotným zásahom.'),
('db-first',1,1,40,'rule','Jedna evidencia pre každý údaj','Najprv nájdi existujúcu položku podľa stabilného identifikátora a over jej vlastníka a rozsah. Zmenu zapíš do príslušnej DB agendy s odkazom na zdroj, verziou, časom a väzbami. Pri opakovaní požiadavky zachovaj pôvodný záznam. Rozpor zachyť na posúdenie. Súbor uchovávaj ako originál alebo verziovaný artefakt, prevádzkový stav čítaj z DB. L0+ sledujú aj duplicitné nástroje a schopnosti.'),
('first-node',1,1,50,'available','Ako uviesť prvý uzol do prevádzky','Použi návod START.md dodaný s rovnakým vydaním. Priprav samostatnú VM alebo vyhradený počítač s Ubuntu Server 24.04 LTS x86-64, aktualizované Ubuntu, účet vlastníka a SSH. Over pôvod archívu, jeho odtlačok a manifest. Spusť kontrolu setup-ubuntu.sh --check, potom ako vlastník inštaláciu cez sudo. Po štarte over lokálnu MariaDB a službu konzoly. Prvú skúšku rob so syntetickým projektom.'),
('pairing',1,1,60,'available','Prvé pripojenie notebooku','Pripoj notebook cez spoločnú LAN alebo schválenú súkromnú sieť. Porovnaj odtlačok SSH servera s odtlačkom od vlastníka zariadenia. Použi spúšťač z rovnakého vydania a adresu vlastníckeho účtu. V pôvodnom prehliadači otvor prvý rozhovor, vyber manažéra a používateľsky potvrď účet v oficiálnom okne. Párovanie notebooku a potvrdenie poskytovateľa sú dva rôzne kroky. Neposielaj do chatu súkromné kľúče ani párovacie kódy.'),
('isolation',1,1,70,'partial','Vlákna, projekty a miestne spracovanie','Pred odoslaním over projekt, vlákno, členov a zvolených adresátov. Pridelenie do jedného projektu neudeľuje prístup do ďalšieho. Predvolenou voľbou pre indexovanie obsahu je lokálne spracovanie. Externé spracovanie vyžaduje súhlas na úrovni ekosystému alebo konkrétneho projektu. Plný miestny multimodálny index a trezor s obnovou sú samostatné rozšírenia. Ich prítomnosť treba preukázať v nastaveniach konkrétnej inštalácie.'),
('billing',1,1,80,'partial','Predplatné, limity a zdroj merania','Odlišuj aplikáciu, prihlásený účet, predplatné, jeho sedadlo a samostatne účtované API. V evidencii priraď predplatné k poskytovateľovi, platbu k predplatnému a časové okno limitu k sedadlu. Pri limite uveď spôsob zistenia, čas a jednotku merania, platnosť a čas resetu len vtedy, ak ho poskytovateľ potvrdil. Pri chýbajúcom údaji ukáž neznámy stav. Pred účtovaným overením modelu si vyžiadaj súhlas. Základ má dátový model; plošný zber limitov a napojenie ekonomického systému sú plánované.'),
('projects',1,1,90,'partial','Prijatie prvého modelového projektu','Použi vymyslený názov a syntetické dáta. Vlastník určí výsledok, hranice, členov, potrebné schopnosti a akceptačnú skúšku. Skontroluj duplicitu, založ projekt a pracovné vlákno, prepoj ich stabilnými ID a urči príjemcov. Po opätovnom prihlásení over rovnaký projekt, prístup členov a históriu. Rozsiahle hierarchie, väzby na priečinky a automatické pripájanie Git repozitárov vyžadujú osobitné overenie.'),
('migration',1,1,100,'partial','Kedy smie agenda prevziať živé zápisy','Prvý manažér dostane iba potvrdené znenie verejného zadania na plán. Pred sprístupnením súkromného zdroja vlastník určí prístup a rozsah. Pre každú agendu over inventár iba na čítanie, mapovanie, testovací import, počet záznamov, referencie, duplicity, návrat a vlastníka akceptácie. Živé zápisy preber až po samostatnej úspešnej skúške a schválení danej agendy. Odoslanie plánu tieto kroky nevykoná.'),
('operations',1,1,110,'partial','Prevádzka, kvalita a zariadenia','V evidencii spájaj zariadenia, ich rozhrania a kapacitu s agentmi, členstvom a projektmi. Rozlišuj posledné meranie od aktuálnej dostupnosti. Základ má upozornenia a časovač kontroly vydaní. Heartbeat celej siete, automatizovaná inventúra, skeny projektov, obnova záloh a odstavenie zastaraných uzlov sa prijímajú samostatnými skúškami. Pri incidente zaznamenaj čas, dopad, zodpovednú osobu a výsledok obnovy.'),
('topology',1,1,120,'planned','Rozšírenie na dva alebo tri uzly','Na jednom uzle sleduj upozornenie o jedinom bode výpadku. Voľba želaného počtu v sprievodcovi eviduje zámer. Pri dvoch uzloch je svedok voliteľný; pri nejasnom rozdelení siete bez svedka musia zápisy čakať. Pri troch uzloch má byť obsah priebežne synchronizovaný a prihlasovanie poskytovateľov nezávislé. Bežné vydanie aktivuj na B najskôr 24 hodín a na C najskôr 36 hodín po A. Pri chybe ďalšiu vlnu zastav. Pred prevádzkou otestuj replikáciu, stratu uzla aj jeho bezpečný návrat.'),
('knowledge',1,1,130,'planned','Znalosti, schopnosti a dostupné nástroje','Pravidlá, systémové návody a zdokumentované schopnosti majú mať vlastníka, verziu, pôvod a dátum posledného overenia. K projektu priraď len potrebné nástroje a oprávnenia. Zmenené SDK a návody najprv prever mimo produkcie. Pre miestne vyhľadávanie obsahu over príslušnosť k projektu, práva čitateľa a odstránenie výsledku po odobratí prístupu. Univerzálna synchronizácia znalostí a index všetkých médií sú plánované.')
ON DUPLICATE KEY UPDATE topic_key=topic_key;

-- Shared operating rule for a newly installed ecosystem. It contains no local identities.
INSERT INTO owner_handbook_topic(topic_key,topic_revision,handbook_revision,sort_order,kind,title,guidance) VALUES
('assignment-readiness',1,1,55,'rule','Komu prideliť prácu','Pred pridelením over aktuálny stav pracovníka, členstvo vo vlákne, oprávnenie na požadovaný úkon a limity účtu, cez ktorý má pracovať. Pri každom meraní skontroluj čas a zdroj. Samotný zápis v registri, zapnuté zariadenie ani prihlásenie nepotvrdzujú prevzatie práce. Ak je agent mimo prevádzky, zaneprázdnený, má vyčerpaný limit alebo chýba čerstvé overenie, nechaj úlohu čakať. Iného pracovníka vyber len v schválenom rozsahu. Zachovaj zvolených adresátov a počet potrebných hlasov. Osobitne eviduj odoslanie, prevzatie agentom a výsledok.')
ON DUPLICATE KEY UPDATE topic_key=topic_key;

CREATE OR REPLACE SQL SECURITY DEFINER VIEW owner_console_start_topics AS
SELECT t.topic_key,t.topic_revision,t.kind,t.sort_order,t.title,t.guidance FROM owner_handbook_topic t
WHERE t.handbook_revision=1 AND NOT EXISTS (
    SELECT 1 FROM owner_handbook_topic later
    WHERE later.topic_key=t.topic_key AND later.handbook_revision=t.handbook_revision
      AND later.topic_revision>t.topic_revision
);
GRANT SELECT ON nexus.owner_console_start_topics TO nexus_owner_console;
