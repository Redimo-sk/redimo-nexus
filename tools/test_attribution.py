# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The attribution of ADDITIONAL-TERMS.md (section 7(b)) is written the same everywhere: in the licence texts, in the
console footer and on every page the console serves. No style sheet of the console, a theme or a module hides the
footer, and the console refuses a page template whose footer lost the attribution or hides it."""
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# The wording is written out here on purpose: a change of the constant alone must fail this test.
WORDING = "Powered by REDIMO Nexus – Ing. Mgr. Milan Pleško – REDIMO – Redimo.sk"
# The footer that carries the attribution: a <footer> and its text paragraph, neither hidden nor styled inline.
_OPEN = r'(?:(?!hidden|style=)[^>])*>'
ATTRIBUTION_FOOTER = re.compile(r'<footer class="[^"]*\bnx-attribution\b[^"]*"' + _OPEN + r'\s*(?:<div' + _OPEN + r'\s*)?'
                                r'<p class="[^"]*\bnx-attribution__text\b[^"]*"' + _OPEN + re.escape(WORDING) + '</p>')
# The owner's console page of the foundation; the footer form of each foundation page is part of the terms work.
CONSOLE_PAGE = "foundation/index.html"
LICENCE_TEXTS = ("ADDITIONAL-TERMS.md", "NOTICE", "README.md", "README.sk.md", "TRADEMARKS.md")
TEXT_SUFFIXES = (".md", ".py", ".html", ".js", ".json", ".css", ".sh", ".toml", ".txt", "")


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def flat(path):
    """The file's text with every run of white space (line breaks of wrapped paragraphs) as one space."""
    return re.sub(r"\s+", " ", read(path))


def tracked_files():
    try:
        out = subprocess.run(["git", "-C", ROOT, "ls-files", "-z"], capture_output=True, check=True).stdout
        return [p for p in out.decode("utf-8").split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        found = []
        for d, dirs, files in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x != ".git"]
            found += [os.path.relpath(os.path.join(d, f), ROOT) for f in files]
        return found


class Attribution(unittest.TestCase):
    def test_the_console_uses_the_agreed_wording(self):
        footers = re.findall(r"<footer\b.*?</footer>", read(CONSOLE_PAGE), re.S)
        self.assertTrue(any(WORDING in " ".join(f.split()) for f in footers), CONSOLE_PAGE)

    def test_licence_texts_carry_it(self):
        for path in LICENCE_TEXTS:
            self.assertIn(WORDING, flat(path), path)
        self.assertIn("> " + WORDING + "\n", read("ADDITIONAL-TERMS.md"),
                      "the quoted attribution of section 1 stands on its own line")
        self.assertIn('"REDIMO" and "Redimo.sk" must stay unchanged', flat("ADDITIONAL-TERMS.md"))

    def test_no_file_keeps_a_shorter_form(self):
        head = "Powered by REDIMO Nexus"
        for path in tracked_files():
            if not path.endswith(TEXT_SUFFIXES) or path.startswith("LICENSES/") or path == "LICENSE":
                continue
            try:
                text = flat(path)
            except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
                continue
            for m in re.finditer(re.escape(head), text):
                if path.endswith(".py") and text[m.end():m.end() + 1] != " ":
                    continue  # the name used in prose, not the attribution
                self.assertEqual(text[m.start():m.start() + len(WORDING)], WORDING, "%s: %r" % (path, text[m.start():m.start() + 90]))

    def test_footer_check_refuses_a_lost_or_hidden_attribution(self):
        good = '<footer class="rd-footer nx-attribution" data-x><div class="in"><p class="nx-attribution__text">%s</p>' % WORDING
        self.assertRegex(good, ATTRIBUTION_FOOTER)
        for bad in (good.replace(" – Redimo.sk", ""),
                    good.replace("<footer class=\"rd-footer nx-attribution\" data-x>", "<footer class=\"rd-footer nx-attribution\" hidden>"),
                    good.replace("data-x>", "style=\"display:none\">"),
                    good.replace("<p class=\"nx-attribution__text\">", "<p class=\"nx-attribution__text\" aria-hidden=\"true\">"),
                    good.replace("<footer", "<div")):
            self.assertIsNone(ATTRIBUTION_FOOTER.search(bad), bad)

    def test_no_style_sheet_hides_the_footer(self):
        hide = re.compile(r"display\s*:\s*none|visibility\s*:\s*(hidden|collapse)|opacity\s*:\s*0(\.0*)?\s*[;}]|"
                          r"font-size\s*:\s*0|clip|height\s*:\s*0|transform\s*:[^;}]*scale\(\s*0", re.I)
        # the footer itself, its inner box and the attribution text (the footer's link list may fold on small screens)
        footer_selector = re.compile(r"nx-attribution|\.rd-footer(?:__inner|__copy)?(?![\w-])")
        for path in tracked_files():
            if not path.endswith(".css"):
                continue
            css = re.sub(r"/\*.*?\*/", "", read(path), flags=re.S)
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
                if footer_selector.search(selectors) and hide.search(body):
                    self.fail("%s: %s { %s }" % (path, selectors.strip(), body.strip()))


class TermsNotice(unittest.TestCase):
    """Section 7: every source file under the additional terms points to them (ADDITIONAL-TERMS.md)."""
    NOTE = "Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md"

    def test_every_agpl_header_points_to_the_terms(self):
        checked = 0
        for path in tracked_files():
            try:
                head = read(path).split("\n")[:8]
            except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
                continue
            if any("SPDX-License-Identifier: AGPL-3.0-only" in l for l in head) and path != "CONTRIBUTING.md":
                checked += 1
                self.assertTrue(any(self.NOTE in l for l in head), path)
        self.assertGreater(checked, 40)

    def test_licence_text_is_the_official_one(self):
        import hashlib
        with open(os.path.join(ROOT, "LICENSE"), "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        # https://www.gnu.org/licenses/agpl-3.0.txt, compared byte by byte on 2026-11-30
        self.assertEqual(digest, "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0")

    def test_files_without_a_header_are_covered(self):
        self.assertIn("# " + self.NOTE, read("REUSE.toml"))
        self.assertIn(self.NOTE, read("CONTRIBUTING.md"), "the header contributors copy")
        self.assertIn("ADDITIONAL-TERMS.md", read("NOTICE"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
