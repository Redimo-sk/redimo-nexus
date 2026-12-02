# Lokálne obsahové vyhľadávanie

Pri bežnej serverovej inštalácii sa vytvorí prázdny odvodený index. Autoritatívne záznamy zostávajú v MariaDB alebo v pôvodnom schválenom úložisku. Inštalátor sťahuje približne 0,6 GB verejných artefaktov. Pri prvom sémantickom dotaze sa model načíta do RAM. Po inštalácii vyhľadávanie zvládne aj server bez internetu.

Správca overí spojenie a počet zaindexovaných úsekov týmto príkazom na novom serveri.

```sh
printf '%s\n' '{"op":"health"}' | sudo /usr/bin/python3 -IB /opt/redimo-nexus/current/vector_client.py
```

Hodnota `stored_sections: 0` je správny stav čistého systému. Spustený Qdrant sám neprehľadáva disky ani chaty. Lokálny model dnes indexuje jednotlivé už pripravené textové úseky UTF-8. Odovzdáva sa obsah úseku, identifikátor schváleného projektu, zdroja a úseku. Pri prekročení 128 tokenov vrátane značiek vrstvy modelu vyžaduje rozdelenie textu volajúcim. Vektor, SHA-256 obsahu a odkazy sú odvodené dáta. Originálny text sa v Qdrante neukladá. Zdroj a úsek používajú stabilné technické ID. Do týchto polí nepatrí osobný názov ani cesta.

## Malá skúška s vlastnými skúšobnými údajmi

Správca najprv vyberie vyhradené číslo testovacieho projektu. Nasledujúce príklady používajú projekt 11, zdroj `sample` a úsek `s1`. Zápis už použitej trojice nahradí jej predchádzajúci vektor. Pri integrácii musí volajúci overiť aktuálnu verziu zdroja a poslať revízie v poradí. Vyhľadávanie vracia najviac päť odkazov, ich obsahové odtlačky a skóre podobnosti.

```sh
client=/opt/redimo-nexus/current/vector_client.py
printf '%s\n' '{"op":"put","project":11,"source":"sample","section":"s1","text":"Záložnú kópiu obnovíme zo snímky."}' | sudo python3 -IB "$client"
printf '%s\n' '{"op":"search","project":11,"text":"How do I restore a backup?"}' | sudo python3 -IB "$client"
printf '%s\n' '{"op":"remove","project":11,"source":"sample","section":"s1"}' | sudo python3 -IB "$client"
```

## Hranica prístupu

Qdrant má súkromný sieťový priestor so slučkou loopback. Na hostiteľskej sieti nemá REST, gRPC ani verejný port. Brána používa výlučne lokálny socket `/run/redimo-nexus-vector.sock` s režimom 0660. Nová inštalácia nepridáva používateľov do jeho skupiny. Oprávnenie na konkrétny projekt sa vyhodnotí pre každý príkaz podľa skutočného UID procesu. Čítanie filtruje číslo projektu aj v Qdrante. Správca systému môže vykonať servisné operácie pre všetky projekty.

Ak má pristupovať samostatný lokálny účet, správca po schválení pridelí skupinu `nexus-vector-clients` a pre dané projektové ID skupinu `nxv-r-ID` pre čítanie alebo `nxv-w-ID` pre čítanie aj zápis. Skupiny projektov vytvorí až pre reálne schválené projekty. Účet môže potrebovať nové prihlásenie pre prístup k socketu. Zmeny projektového členstva brána číta pri každom dotaze. Zdieľaný účet konzoly alebo viacerých ľudí sa týmto spôsobom nesmie vybaviť spoločným oprávnením.

Toto rozhranie prijíma iba úseky schválené na vyhľadávanie v celom danom projekte. Pred pripojením webovej konzoly, agentov, osobných zdrojov alebo úsekov s užšími právami je potrebné prepojiť aktuálne identity, členstvá a ACL zdrojov s MariaDB, vrátane revokácie a retencie. Pre súbory, priečinky a externé úložiská ešte treba konektory, sledovanie zmien, autorizované čítanie a dávkové rozdelenie. OCR, obrázky, audio, video a 3D vyžadujú samostatné extraktory. Táto inštalácia z nich zatiaľ nevykazuje žiadne pokrytie.

## Obnova

Obnoviteľná kolekcia `nexus_text_minilm_e8f8c211_fp32_v1` používa presne tento model a postup. Pri konzistentnej zálohe Qdrant podporuje collection snapshot. Snímka obsahuje údaje všetkých projektov. Patrí pod rovnakú ochranu a šifrovanie ako zdrojové dáta. Pri autorizovanej obnove použije správca overenú snímku, rovnakú verziu Qdrantu a samostatný prázdny dátový adresár. Obnovu spustí vo vyhradenom prostredí cez oficiálny prepínač `--snapshot cesta:meno_kolekcie`. Porovná počty úsekov, kontrolné dotazy, oprávnenia a zmeny retencie od času snímky. Až po ich zosúladení sprístupní index. Skúška distribúcie tento návrat meria na fiktívnych dátach. Automatický časovač záloh ani prechod klientov na obnovenú inštanciu táto fáza nenastavuje.

## Distribučné zdroje

Qdrant v1.20.3 používa oficiálnu zostavu pre Linux x86-64. Inštalátor overuje SHA-256 archívu aj výslednej binárky. Model Sentence Transformers je pripnutý na Git revíziu `e8f8c211226b894fcb81acc59f3b34ba3efd5f42` a dva SHA-256. Kód modelu sa nesťahuje ani nespúšťa. Lokálny CPU runtime načíta graf ONNX, vypočíta priemer tokenových vektorov a normalizuje 384 súradníc. Závislosti sú pripnuté na binárne kolesá Python 3.12 a SHA-256 z PyPI. Licencie a pôvodné oznámenia knižníc zostávajú v ich nainštalovaných distribúciách.

- [Qdrant a licencia Apache-2.0](https://github.com/qdrant/qdrant/releases/tag/v1.20.3)
- [Oficiálny viacjazyčný model a jeho licencia Apache-2.0](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/e8f8c211226b894fcb81acc59f3b34ba3efd5f42)
- [Obnova kolekcií podľa dokumentácie Qdrantu](https://qdrant.tech/documentation/operations/snapshots/)
