# Lokálne obsahové vyhľadávanie

Pri bežnej serverovej inštalácii sa vytvorí prázdny odvodený index. Autoritatívne záznamy zostávajú v MariaDB alebo v pôvodnom schválenom úložisku. Inštalátor sťahuje približne 0,6 GB verejných artefaktov. Pri prvom sémantickom dotaze sa model načíta do RAM. Po inštalácii vyhľadávanie zvládne aj server bez internetu.

Správca overí spojenie a počet zaindexovaných úsekov týmto príkazom na novom serveri.

```sh
printf '%s\n' '{"op":"health"}' | sudo /usr/bin/python3 -IB /opt/redimo-nexus/current/vector_client.py
```

Hodnota `stored_sections: 0` je správny stav čistého systému. Spustený Qdrant sám neprehľadáva disky ani chaty. Lokálny model dnes indexuje jednotlivé už pripravené textové úseky UTF-8. Odovzdáva sa obsah úseku, identifikátor schváleného projektu, zdroja a úseku. Pri prekročení 128 tokenov vrátane značiek vrstvy modelu vyžaduje rozdelenie textu volajúcim. Vektor, SHA-256 obsahu a odkazy sú odvodené dáta. Originálny text sa v Qdrante neukladá. Zdroj a úsek používajú stabilné technické ID. Do týchto polí nepatrí osobný názov ani cesta.

## Prvý schválený dokument

V prehliadači otvor **Projekty**. Čistá inštalácia zobrazí **Schválené zdroje pre lokálne vyhľadávanie: 0**. V projektovom rozhovore môžeš priložiť krátky súbor TXT alebo MD v UTF-8. Otvor **Lokálne vyhľadávanie v dokumentoch projektu**, pri konkrétnej prílohe vyber **Povoliť lokálne indexovanie** a potom **Indexovať schválený obsah**. Prvý krok uloží do MariaDB povolenie vlastníka pre presný obsahový SHA-256. Druhý načíta pôvodnú prílohu z databázy a lokálne vytvorí vektor. Pri neúspešnom spracovaní zostane dokument v stave čakajúcom na indexovanie. Súbor môže mať najviac 8192 bajtov a jeho text musí vojsť do 128 tokenov vrátane značiek modelu. Dlhší text treba rozdeliť pred priložením.

Do vyhľadávacieho poľa v tej istej agende zadaj otázku. Zobrazia sa odkazy na najviac päť dostupných projektových dokumentov. Kliknutím prejdeš na pôvodnú prílohu vo vlákne. **Odobrať prístup a odstrániť vektor** okamžite odvolá povolenie v MariaDB. Ak je vektorová služba nedostupná, konzola ukáže čakanie na fyzické odstránenie. Po obnovení služby sa dá čistenie tým istým tlačidlom zopakovať.

## Kto vidí výsledky

Prístup má spárovaný aktívny vlastník a len v aktívnom projekte, ktorý vlastní a ku ktorému patrí konkrétne vlákno. Rozhodujú tabuľky osôb, projektov, vlákien, príloh a osobitných grantov MariaDB. Osobný prvý rozhovor, cudzie projekty a dokumenty bez aktuálneho súhlasu sú vylúčené. Pred zápisom sa overí aktuálny obsahový odtlačok. Pred vyhľadaním sa povolené ID filtrujú v databáze aj v Qdrante a pri vrátení sa porovná odtlačok každého výsledku. Po zmene pôvodného obsahu treba súhlas obnoviť. Snímka Qdrantu sama neobnovuje práva.

Qdrant používa súkromný sieťový priestor so slučkou loopback. Na hostiteľskej sieti nemá REST, gRPC ani verejný port. Interný Unix socket patrí účtu konzoly s režimom 0600. Overuje sa skutočné UID volajúceho. Správca môže cez socket získať technický počet uložených úsekov. Počet fyzických vektorov sa pri čakajúcom čistení môže líšiť od počtu dokumentov viditeľných v konkrétnom projekte.

Táto fáza sprístupňuje dokumenty jedinému vlastníkovi cez jeho existujúcu autorizáciu. Automatické mapovanie osôb a agentov na projektové členstvá, prehľadávanie diskov, externé konektory, OCR, obrázky, audio, video a 3D vyžadujú ďalšiu integráciu. Pri inštalácii sa nevyberie žiadny zdroj.

## Obnova

Obnoviteľná kolekcia `nexus_docs_minilm_e8f8c211_fp32_v1` používa presne tento model a postup. Pri konzistentnej zálohe Qdrant podporuje collection snapshot. Snímka obsahuje údaje všetkých projektov. Patrí pod rovnakú ochranu a šifrovanie ako zdrojové dáta. Pri autorizovanej obnove použije správca overenú snímku, rovnakú verziu Qdrantu a samostatný prázdny dátový adresár. Obnovu spustí vo vyhradenom prostredí cez oficiálny prepínač `--snapshot cesta:meno_kolekcie`. Porovná počty úsekov, kontrolné dotazy, oprávnenia a zmeny retencie od času snímky. Až po ich zosúladení sprístupní index. Skúška distribúcie tento návrat meria na fiktívnych dátach. Pri výmaze prílohy alebo strate projektu už databáza nevráti jeho dokumenty. Ak boli vymazané priamo správcom mimo konzoly, fyzické zvyšky v indexe alebo snímkach vyžadujú osobitné čistenie podľa retencie. Automatický časovač záloh ani prechod klientov na obnovenú inštanciu táto fáza nenastavuje.

## Distribučné zdroje

Qdrant v1.20.3 používa oficiálnu zostavu pre Linux x86-64. Inštalátor overuje SHA-256 archívu aj výslednej binárky. Model Sentence Transformers je pripnutý na Git revíziu `e8f8c211226b894fcb81acc59f3b34ba3efd5f42` a dva SHA-256. Kód modelu sa nesťahuje ani nespúšťa. Lokálny CPU runtime načíta graf ONNX, vypočíta priemer tokenových vektorov a normalizuje 384 súradníc. Závislosti sú pripnuté na binárne kolesá Python 3.12 a SHA-256 z PyPI. Licencie a pôvodné oznámenia knižníc zostávajú v ich nainštalovaných distribúciách.

- [Qdrant a licencia Apache-2.0](https://github.com/qdrant/qdrant/releases/tag/v1.20.3)
- [Oficiálny viacjazyčný model a jeho licencia Apache-2.0](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42)
- [Obnova kolekcií podľa dokumentácie Qdrantu](https://qdrant.tech/documentation/operations/snapshots/)
