# SPDX-License-Identifier: AGPL-3.0-only
"""2001161: kazda skuska zachyti svoju chybu. Pre kazdy mutant kopia stromu s jednou zmenou, beh skusky, ocakava sa zlyhanie.
Len v jednorazovom kontajneri dielne ako root:  python3 tools/test-redirect-mutanty.py <python so SDK>"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
PY = sys.argv[1] if len(sys.argv) > 1 else sys.executable
BB = "brana-botov/brana_boti.py"
IG = "foundation/install_grokbot.py"
VM = "tools/vm119/preinstalacia-brany.sh"
REDIRECT = [PY, "-B", "brana-botov/testy/skuska_redirect.py"]
# testy instalatora bez gitu (kopia stromu nema .git): vlastnik, cista instalacia, text
INSTALL = ["python3", "-B", "-m", "unittest", "tools/test_grokbot_install.py", "-k", "owner", "-k", "clean", "-k", "with_owner"]
PREINST = ["bash", "tools/test-preinstalacia-brany.sh"]
MUTANTY = [
    # R7 kolo 2 (O5): clenstvo vlastnika a typ uid su samostatne mutanty
    ("bez poistky vlastnika (ina osoba cez konzolu)", BB, "if type(za_uid) is not int or za_uid <= 0 or za_uid not in VLASTNIK_UID_VYSLOVNE:", "if type(za_uid) is not int or za_uid <= 0:", REDIRECT, "A3"),
    ("typ uid vlastnika sa neoveri (bool)", BB, "if type(za_uid) is not int or za_uid <= 0 or za_uid not in VLASTNIK_UID_VYSLOVNE:", "if za_uid not in VLASTNIK_UID_VYSLOVNE:", REDIRECT, "Z3"),
    ("predvolene uid plati ako vlastnik", BB, "    if not VLASTNIK_UID_VYSLOVNE:\n        return zle(\"vlastnik-nenastaveny\")", "    pass", REDIRECT, "A4"),
    ("priamy socket smie menit", BB, '    if subjekt.get("cez") != "konzola":\n        return zle("nepovolene-uid")', "    pass", REDIRECT, "A1"),
    ("odmietnutie jadra sa ignoruje", BB, '    if not d["allowed"]:\n        return zle("cudzia-uroven"', '    if False:\n        return zle("cudzia-uroven"', REDIRECT, "A6"),
    ("stara revizia az po skuske", BB, "    if redirect_revizia(redirect_zoznam(stare), stare) != rev:\n        return zle(\"zmena-medzitym\")\n    povolene", "    povolene", REDIRECT, "V9b"),
    ("revizia sa v transakcii neoveri", BB, "        if redirect_revizia(redirect_zoznam(stare), stare) != rev:\n            UL.audit_v", "        if False:\n            UL.audit_v", REDIRECT, "V9d"),
    ("skuska pred zapisom sa vynecha", BB, "if a not in stare and not await redirect_skuska(a, povolene):", "if False:", REDIRECT, "V9 "),
    ("skuska porovna dotaz po rozlozeni", BB, '    if p.query != o.query + ("&" if o.query else "") + urlencode([("code", kod), ("state", state)]):\n        return False', "    pass", REDIRECT, "V11"),
    ("env bez kontroly zachovania dotazu", BB, "or any(redirect_chyba(x) or not redirect_dotaz_zachovany(x) for x in _REDIRECT_POLOZKY)", "or any(redirect_chyba(x) for x in _REDIRECT_POLOZKY)", REDIRECT, "E7"),
    ("audit neuspechu bez odtlackov", BB, ',\n                                      stary_sha=hash_z(stare), novy_sha=hash_z(nove)))', '))', REDIRECT, "V9c"),
    ("adresa v oboch zdrojoch ako sprievodca", BB, 'z.setdefault(a, "sprievodca")', 'z[a] = "sprievodca"', REDIRECT, "U2"),
    ("duplicita sa prijme", BB, "if redirect_chyba(a) or a in nove[:i]:", "if redirect_chyba(a):", REDIRECT, "V4"),
    ("nekanonicka adresa sa prijme", BB, 'if str(_URL.validate_python(a)) != a:\n            return "nekanonicka"', "_URL.validate_python(a)", REDIRECT, "V5"),
    # navrh pri duplicite: ekvivalentny mutant (duplicita platnej adresy je kanonicka, navrh je None aj bez podmienky)
    ("bot zvonku bez adresy prejde", BB, 'and not redirect_povolene()):\n            return zle("bot_redirect_missing")', 'and False):\n            return zle("bot_redirect_missing")', REDIRECT, "P3"),
    ("verejny klient bez adresy v transakcii", BB, '    if not povolene:\n        # v tej istej zapisovej transakcii', '    if False:\n        # v tej istej zapisovej transakcii', REDIRECT, "P6"),
    ("audit s celymi adresami", BB, 'pocet=len(nove),', 'pocet=len(nove), adresy=nove,', REDIRECT, "D2"),
    ("prazdne spojenie brany sa audituje", BB, '            if prvy == b"":\n                return', "            pass", REDIRECT, "S1"),
    ("prazdne spojenie bez auditu pre kazde uid", BB, "        brana = uid is not None and uid == os.getuid()", "        brana = uid is not None", REDIRECT, "S4"),
    ("uid brany v zozname vlastnika sa spracuje", BB, "        if brana or uid is None or (uid not in VLASTNIK_UID and not konzola):", "        if uid is None or (uid not in VLASTNIK_UID and not konzola):", REDIRECT, "S7"),
    ("uid brany = uid konzoly sa spracuje", BB, "        if brana or uid is None or (uid not in VLASTNIK_UID and not konzola):", "        if (brana and not konzola) or uid is None or (uid not in VLASTNIK_UID and not konzola):", REDIRECT, "S9"),
    ("H1 multipart pri POST sa pusti", BB, '                return "redirect_typ_obsahu"', "                pass", REDIRECT, "R10"),
    ("H1 viac hlaviciek Content-Type sa pusti", BB, "if len(typy) != 1 or typy[0]", "if not typy or typy[-1]", REDIRECT, "R11"),
    ("H1 HEAD sa kontroluje z dotazu", BB, '        else:\n            return "redirect_metoda"', '        else:\n            text = query.decode("latin-1")', REDIRECT, "R12"),
    ("prazdny zoznam /authorize s kodom presnej zhody", BB, '        if hodnoty and not povolene:\n            return "redirect_nenastaveny"\n', "", REDIRECT, "R16"),
    ("prazdny zoznam /register s kodom presnej zhody", BB, '        if isinstance(uri, list) and uri and not povolene:\n            return "redirect_nenastaveny"\n', "", REDIRECT, "R17"),
    ("O1 vydany kod sa pri odobrati nezneplatni", BB, '                db.execute("DELETE FROM kody WHERE hash = ?", (k["hash"],))\n', "", REDIRECT, "O1"),
    ("env bez kontroly pri starte", BB, "if (len(_REDIRECT_POLOZKY) > REDIRECT_MAX or len(set(_REDIRECT_POLOZKY)) != len(_REDIRECT_POLOZKY)\n        or any(redirect_chyba(x) or not redirect_dotaz_zachovany(x) for x in _REDIRECT_POLOZKY)):", "if False:", REDIRECT, "E1"),
    ("env sa oreze a deduplikuje", BB, '_REDIRECT_POLOZKY = _REDIRECT_SUROVE.split(",") if _REDIRECT_SUROVE else []', '_REDIRECT_POLOZKY = sorted({x.strip() for x in _REDIRECT_SUROVE.split(",") if x.strip()})', REDIRECT, "E4"),
    ("presna zhoda /authorize sa vynecha", BB, '        if hodnoty and hodnoty[0] not in povolene:\n            return "redirect_presna_zhoda"', "        pass", REDIRECT, "R2"),
    ("duplicitna redirect_uri sa prijme", BB, '        if len(hodnoty) > 1:\n            return "redirect_duplicitny"', "        pass", REDIRECT, "R4"),
    ("presna zhoda /register sa vynecha", BB, 'if isinstance(uri, list) and any(not isinstance(u, str) or u not in povolene for u in uri):', "if False:", REDIRECT, "R8"),
    ("uid vlastnika aj z nie-ASCII cislic", BB, "        if not (x.isascii() and x.isdigit()) or int(x) > 2147483647:\n            raise ValueError(\"uid\")\n        vys.add", "        vys.add", REDIRECT, "Z2"),
    ("instalator zapise uid bez 0", IG, '"0,%d" % uid', '"%d" % uid', INSTALL, "test_with_owner_text"),
    ("instalator nahradi hodnotu namiesto doplnenia", IG, '"%s,%d" % (val, uid) if have else', '"0,%d" % uid if have else', INSTALL, "test_with_owner_text"),
    ("instalator porovna uid textovo", IG, "            have = uid_zoznam(val)\n            if uid in have:", "            have = uid_zoznam(val)\n            if str(uid) in val.split(\",\"):", INSTALL, "test_with_owner_text"),
    ("instalator strati CRLF", IG, '        end = line[len(body):] or "\\n"', '        end = "\\n"', INSTALL, "test_with_owner_text"),
    ("instalator zapise novu konfiguraciu dvakrat", IG, "put(conf,with_owner(CONFIG,uid),CONF_MODE)", "put(conf,CONFIG,CONF_MODE)", INSTALL, "test_clean_install_single_write_with_owner"),
    ("volnejsi rezim konfiguracie sa ponecha", IG, "newmode=mode if not mode & ~CONF_MODE else CONF_MODE", "newmode=mode", INSTALL, "test_owner_looser_mode_tightened_to_0640"),
    ("instalator bez vazby vlastnika pokracuje", IG, "    uid=ops.owner_uid()\n", "    uid=1000\n", INSTALL, "test_owner_binding_missing_changes_nothing"),
    ("navrat nevrati brana.env", VM, '    kopia "$Z/brana.env" "$ENVF" || bad "obnova brana.env zlyhala"\n', "", PREINST, "návrat po inštalácii"),
    ("zaloha sa neoveri pred instalaciou", VM, '    [ "$fail" = 0 ] || { echo "záloha zlyhala, inštalátor sa nespustil, nič sa nezmenilo"; koniec; }\n', "", PREINST, "zlyhaná záloha"),
    ("chyba startu pri navrate sa ignoruje", VM, '    $SYSTEMCTL start $U_MOST $U_BRANA || bad "štart mosta a brány zlyhal"', '    $SYSTEMCTL start $U_MOST $U_BRANA || true', PREINST, "zlyhaný štart"),
    ("kontrola zapise log", VM, 'if [ "$REZIM" != kontrola ]; then\n    LOGDIR', 'if true; then\n    LOGDIR', PREINST, "kontrola: PASS"),
    ("bez zamku", VM, '    exec 9>"$LOGDIR/.zamok" && flock -n 9 || { echo "beží iný beh opätovnej inštalácie"; exit 2; }\n', "", PREINST, "súbežný beh"),
    ("odobrate uid sa prijme", VM, '        elif [ "$chyba_uid" != 0 ]; then bad "NEXUS_BRANA_VLASTNIK_UID: inštalátor odobral uid"\n', "", PREINST, "inštalátor by odobral uid"),
    ("H2 navrat bez overenia zalohy", VM, '    zaloha_ok "$Z" || { bad "záloha behu $C nesedí so snímkou: nič sa nezastavilo ani neprepísalo"; return; }\n', "", PREINST, "H2: poškodená záloha"),
    ("H2 kopie zalohy sa neoveria voci snimke", VM, '    [ "$fail" = 0 ] && { zaloha_ok "$Z" || bad "záloha nesedí so snímkou (zdroj sa medzitým zmenil)"; }\n', "", PREINST, "H2: zdroj zmenený"),
    ("H2 navrat porovna len interpret", VM, '[ "$(argv $U_BRANA)" = "$(hod exec_argv)" ] && ', "", PREINST, "H2: návrat s iným argumentom"),
    ("M5 uid textovo (01000 != 1000)", VM, "    | awk '/^[0-9]+$/ { sub(/^0+/, \"\"); print ($0 == \"\" ? \"0\" : $0); next } { print \"X\" }' | sort -u; }", "    | sort -u; }", PREINST, "M5: 01000"),
    ("M5 uid vlastnika sa neoveri", VM, '        elif ! echo "$po" | grep -qx "$vl"; then bad "NEXUS_BRANA_VLASTNIK_UID: chýba uid vlastníka $vl"\n', "", PREINST, "M5: zoznam s 0"),
    ("M5 nezmenene 0644 sa prijme", VM, '        elif volne "$ma"; then bad "brana.env: práva $ma voľnejšie ako 640"\n', "", PREINST, "M5: nezmenené 0644"),
    ("instalator pri cistej instalacii bez zaznamu uid", IG, '        changed["gateway"]=True\n        print("GrokBot: vlastník brány doplnený do %s (uid %d)."%(OWNER_KEY,uid))\n    # 2001161', '        changed["gateway"]=True\n    # 2001161', INSTALL, "test_clean_install_single_write_with_owner"),
]


def main():
    zle = 0
    for i, (nazov, subor, stare, nove, prikaz, bod) in enumerate(MUTANTY, 1):
        with tempfile.TemporaryDirectory(prefix="mutant-") as t:
            Path(t).chmod(0o755)   # skuska_redirect spusta klienta pod inym uid zo stromu kopie
            kopia = Path(t) / "s"
            shutil.copytree(TOP, kopia, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            f = kopia / subor
            text = f.read_text("utf-8")
            if text.count(stare) != 1:
                print("ZLE  M%d %s: kotva %d-krat" % (i, nazov, text.count(stare)), flush=True)
                zle += 1
                continue
            f.write_text(text.replace(stare, nove), "utf-8")
            r = subprocess.run(prikaz, cwd=kopia, capture_output=True, text=True, timeout=600)
            vystup = (r.stdout + r.stderr).splitlines()
            # zachyteny len vtedy, ked jeho bod zlyha kontrolou (riadok "ZLE  <bod>" alebo unittest "FAIL: <bod>"), nie
            # chybou skusky: unittest "ERROR:" (vynimka v teste) a zachytena vynimka skusky ('vynimka') sa nepocitaju
            # (R7 kolo 2, O5); Traceback pri unittest FAIL je sucast vypisu zlyhanej kontroly
            vzor = re.compile(r"^(ZLE  |FAIL: )" + re.escape(bod.strip()) + r"(?=[\s:,(]|$)")
            zlyhane = [l for l in vystup if vzor.match(l) and "'vynimka'" not in l]
            zachytene = r.returncode != 0 and bool(zlyhane) and not any(l.startswith("ERROR:") for l in vystup)
            dovod = zlyhane[:1] or [l for l in vystup if l.startswith(("ZLE", "FAIL", "ERROR", "Traceback"))][:2] or vystup[-3:]
            print("%s M%d %s -> %s %s" % ("OK  " if zachytene else "ZLE ", i, nazov, "zachyteny" if zachytene else "NEZACHYTENY", dovod), flush=True)
            zle += not zachytene
    print("MUTANTY %d/%d zachytene" % (len(MUTANTY) - zle, len(MUTANTY)))
    sys.exit(1 if zle else 0)


if __name__ == "__main__":
    main()
