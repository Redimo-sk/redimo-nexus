-- SPDX-License-Identifier: AGPL-3.0-only
-- Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
-- Owner rule of 8. 12. 2026 for L0+ managers: targeted tests after a partial change (tools/select_tests.py).
-- Adds one topic to the local operating guide; earlier topics and revisions stay untouched (insert only, rerunnable).
USE nexus;
INSERT INTO owner_handbook_topic(topic_key,topic_revision,handbook_revision,sort_order,kind,title,guidance)
SELECT 'targeted-testing',1,1,57,'rule','Cielené testovanie po zmene','Po čiastkovej zmene spusti len skúšky dotknutých častí a ich priamych závislostí. Výber urob nástrojom tools/select_tests.py od poslednej revízie so schváleným dokladom a výsledok aj s dôvodom zaznamenaj. Schválené časti, do ktorých zmena nezasiahla, si ponechávajú svoj doklad; neopakuj ich. Celú sadu spusti len pri zmene spoločného jadra alebo na výslovnú žiadosť a dôvod zapíš vopred. Súbor, ktorý nepokrýva žiadna skúška, doplň do mapy skúšok alebo vysvetli; nič nevynechávaj potichu. Posúdenie zmeny sa týka len rozdielu oproti schválenej revízii.'
FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM owner_handbook_topic WHERE topic_key='targeted-testing' AND topic_revision=1);