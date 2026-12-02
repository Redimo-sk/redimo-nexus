-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Release-owned public content. Preserve old revisions when inserting a new release.
USE nexus;
CREATE TABLE IF NOT EXISTS owner_public_handbook (
    revision INT UNSIGNED PRIMARY KEY,
    guide TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    migration_task TEXT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
    brief_sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE
) ENGINE=InnoDB;
INSERT INTO owner_public_handbook(revision,guide,migration_task,brief_sha256)
VALUES (1,'Príručka prvého manažéra L0+ · revízia 1

Vlastník určuje cieľ a schvaľuje konkrétny úkon. Zaznamenaj pôvod údajov a vlastníka v DB. Pred vytvorením záznamu over jeho existenciu a použi odkaz. Pri rozpore alebo nejasnom oprávnení požiadaj vlastníka o rozhodnutie.

Čistá inštalácia používa Ubuntu Server 24.04 LTS na x86-64. Inštalačný návod START.md je súčasťou balíka. Vlastník otvorí konzolu zo svojho NB/PC cez súkromné spojenie SSH. Párovanie notebooku a potvrdenie účtu poskytovateľa sú dva samostatné kroky. Prihlásenie, kód aj kľúč zadáva vlastník iba v určenom rozhraní.

Vlastník môže v sprievodcovi vybrať manažérov a cez miestnu bránu pripraviť podporovanú aplikáciu. Výber počtu uzlov vyjadruje zámer. Pridanie servera, replikácia a obnova viacerých uzlov vyžadujú samostatnú prípravu, skúšku a schválenie. Tento krok neposkytuje správcovský prístup.

Členovia projektového rozhovoru potrebujú aktívnu väzbu na projekt aj overené pripojenie. Text a prílohy adresované vo vlákne sa ukladajú miestne. Lokálna doručenka preukazuje uloženie. Zverejnenie údajov projektu alebo ich odoslanie poskytovateľovi vyžaduje osobitne oprávnený postup.

Pri novom projekte môže vlastník vytvoriť projekt a jeho rozhovor. Pri migrácii môže po náhľade samostatne schváliť verejné zadanie pre vybraného manažéra. Plán ani úspešná textová odpoveď nepovoľujú import, prístup k súkromným zdrojom alebo živé zápisy.

Predplatné, sedadlá a časové okná limitov majú v databáze vlastnú evidenciu. Bez merania s časom a zdrojom uveď stav aj čas resetu ako neznáme. Prihlásená aplikácia sama nepotvrdzuje zostávajúcu kvótu. Čistý základ nezbiera limity všetkých účtov automaticky.','Priprav plán migrácie existujúceho ekosystému do Redimo Nexus. V slovenčine navrhni poradie agend, inventarizáciu cez prístup iba na čítanie, skúšobný import, kontrolu počtov, väzieb a duplicít, overenie obnovy a podmienky schválenia živých zápisov vlastníkom pre každú agendu. Na konci uveď prvú otázku pre vlastníka. Máš iba toto zadanie, bez údajov zdroja.','0fede21970b822506b9a72aecf000abd7141dfbb903f7e60c2bdccdd370122fa')
ON DUPLICATE KEY UPDATE revision=revision;
ALTER TABLE owner_migration_attempt ADD COLUMN IF NOT EXISTS handbook_revision INT UNSIGNED NULL REFERENCES owner_public_handbook(revision);
GRANT SELECT ON nexus.owner_public_handbook TO nexus_owner_console;

-- An old server can still be terminating while the schema is upgraded.
DELIMITER //
CREATE OR REPLACE TRIGGER require_confirmed_handbook BEFORE INSERT ON owner_migration_attempt
FOR EACH ROW
BEGIN
    IF NEW.handbook_revision IS NULL OR NEW.handbook_revision<>1 THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='brief_preview_changed';
    END IF;
END//
DELIMITER ;
