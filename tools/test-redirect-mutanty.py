# SPDX-License-Identifier: AGPL-3.0-only
"""2001161: kazda skuska zachyti svoju chybu. Pre kazdy mutant kopia stromu s jednou zmenou, beh skusky, ocakava sa zlyhanie.
Len v jednorazovom kontajneri dielne ako root:  python3 tools/test-redirect-mutanty.py <python so SDK>"""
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
    ("bez poistky vlastnika (ina osoba cez konzolu)", BB, 'if subjekt.get("uid") not in VLASTNIK_UID_VYSLOVNE or not subjekt.get("uid"):', "if False:", REDIRECT),
    ("predvolene uid plati ako vlastnik", BB, "    if not VLASTNIK_UID_VYSLOVNE:\n        return zle(\"vlastnik-nenastaveny\")", "    pass", REDIRECT),
    ("priamy socket smie menit", BB, '    if subjekt.get("cez") != "konzola":\n        return zle("nepovolene-uid")', "    pass", REDIRECT),
    ("odmietnutie jadra sa ignoruje", BB, '    if not d["allowed"]:\n        return zle("cudzia-uroven"', '    if False:\n        return zle("cudzia-uroven"', REDIRECT),
    ("zastarana revizia sa zapise", BB, "if redirect_revizia(redirect_zoznam(stare)) != rev:", "if False:", REDIRECT),
    ("skuska pred zapisom sa vynecha", BB, "if a not in stare and not redirect_skuska(a, povolene):", "if False:", REDIRECT),
    ("adresa v oboch zdrojoch ako sprievodca", BB, 'z.setdefault(a, "sprievodca")', 'z[a] = "sprievodca"', REDIRECT),
    ("duplicita sa prijme", BB, "if redirect_chyba(a) or a in nove[:i]:", "if redirect_chyba(a):", REDIRECT),
    ("nekanonicka adresa sa prijme", BB, 'if str(_URL.validate_python(a)) != a:\n            return "nekanonicka"', "_URL.validate_python(a)", REDIRECT),
    ("bot zvonku bez adresy prejde", BB, 'and not redirect_povolene()):\n            return zle("bot_redirect_missing")', 'and False):\n            return zle("bot_redirect_missing")', REDIRECT),
    ("audit s celymi adresami", BB, 'pocet=len(nove),', 'pocet=len(nove), adresy=nove,', REDIRECT),
    ("prazdne spojenie brany sa audituje", BB, '                if prvy == b"":\n                    return', "                pass", REDIRECT),
    ("prazdne spojenie bez auditu pre kazde uid", BB, "            if uid == os.getuid():", "            if True:", REDIRECT),
    ("env bez kontroly pri starte", BB, "if len(REDIRECT_ENV) > REDIRECT_MAX or any(redirect_chyba(x) for x in REDIRECT_ENV):", "if False:", REDIRECT),
    ("instalator zapise uid bez 0", IG, '"%s=0,%d\\n" % (OWNER_KEY, uid)', '"%s=%d\\n" % (OWNER_KEY, uid)', INSTALL),
    ("instalator nahradi hodnotu namiesto doplnenia", IG, 'lines[i] = "%s=%s,%d\\n" % (OWNER_KEY, val, uid)', 'lines[i] = "%s=0,%d\\n" % (OWNER_KEY, uid)', INSTALL),
    ("instalator bez vazby vlastnika pokracuje", IG, "    uid=ops.owner_uid()\n", "    uid=1000\n", INSTALL),
    ("navrat nevrati brana.env", VM, '    cp -a "$ENVF.pred-$C" "$ENVF"\n', "", PREINST),
]


def main():
    zle = 0
    for i, (nazov, subor, stare, nove, prikaz) in enumerate(MUTANTY, 1):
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
            zachytene = r.returncode != 0
            vystup = (r.stdout + r.stderr).splitlines()
            dovod = [l for l in vystup if l.startswith(("ZLE", "FAIL", "AssertionError"))][:2] or vystup[-3:]
            print("%s M%d %s -> %s %s" % ("OK  " if zachytene else "ZLE ", i, nazov, "zachyteny" if zachytene else "NEZACHYTENY", dovod), flush=True)
            zle += not zachytene
    print("MUTANTY %d/%d zachytene" % (len(MUTANTY) - zle, len(MUTANTY)))
    sys.exit(1 if zle else 0)


if __name__ == "__main__":
    main()
