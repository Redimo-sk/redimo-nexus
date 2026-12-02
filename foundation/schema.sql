-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Additional terms in ADDITIONAL-TERMS.md.
CREATE TABLE kind (code TEXT PRIMARY KEY, label TEXT UNIQUE NOT NULL);
CREATE TABLE item (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL REFERENCES kind, name TEXT NOT NULL,
 parent INTEGER REFERENCES item, detail TEXT NOT NULL DEFAULT '',
 CHECK(length(trim(name)) BETWEEN 1 AND 160)
);
CREATE UNIQUE INDEX one_item ON item(kind,ifnull(parent,0),name COLLATE NOCASE);
CREATE TABLE link (a INTEGER REFERENCES item NOT NULL,b INTEGER REFERENCES item NOT NULL,
 PRIMARY KEY(a,b),CHECK(a<b));
CREATE TABLE message (id INTEGER PRIMARY KEY, thread INTEGER NOT NULL REFERENCES item,
 author INTEGER NOT NULL REFERENCES item, body TEXT NOT NULL CHECK(length(trim(body))>0),
 at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE subscription (item INTEGER PRIMARY KEY REFERENCES item, due TEXT NOT NULL,
 minor_units INTEGER NOT NULL CHECK(minor_units>=0),currency TEXT NOT NULL CHECK(length(currency)=3));
INSERT INTO kind VALUES ('org','Organizácia'),('agent','Agenti L0+'),('device','Zariadenia'),
 ('project','Projekty'),('chat','X-Hub'),('task','Úlohy'),('skill','Schopnosti a nástroje'),
 ('subscription','Predplatné'),('limit','Limity'),('rule','DNA Redimo.sk'),
 ('guide','Návody a znalosti'),('source','Zdroje indexu'),('quality','Kvalita a súlad'),
 ('security','Bezpečnosť'),('ops','Prevádzka');
INSERT INTO item(id,kind,name,detail) VALUES
 (1,'org','CEO','Vlastník inštalácie a smerovania.'),
 (2,'chat','Prvý rozhovor','Lokálny zápis CEO. Pripojenie poskytovateľa vyžaduje samostatný adaptér.'),
 (3,'device','Hlavný server','Logické miesto jadra. Parametre doplní vlastník.'),
 (4,'rule','Autoritatívny záznam','Každý údaj má vlastníka, jeden záväzný záznam a dohľadateľný pôvod.'),
 (5,'rule','Ľudské rozhodnutie','Chráň súkromie, uvádzaj neistotu a konflikt záujmov. Pri závažnej nezhode rozhoduje CEO.'),
 (6,'guide','Prvá úloha','Vyber poskytovateľov L0+, vytvor projekt, prepoj ho s rozhovorom a zapíš cieľ a kritériá prijatia.'),
 (7,'rule','Rozsah prístupu','Schopnosť nástroja a oprávnenie na konkrétny úkon sa evidujú samostatne.'),
 (8,'rule','Opätovné použitie','Pred založením schopnosti, návodu alebo projektu vyhľadaj existujúci záznam a použi odkaz.');
INSERT INTO link VALUES(1,2);
PRAGMA user_version=1;
