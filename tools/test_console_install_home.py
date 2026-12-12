# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise the actual installer guard with deterministic HTTP fixtures and no network."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "foundation"
sys.path.insert(0, str(APP))
import console_assets

def sha(data):
    return hashlib.sha256(data).hexdigest()

SCRIPT = (APP / "setup-ubuntu.sh").read_text(encoding="utf-8")
GUARD = SCRIPT[SCRIPT.index("console_url=http://127.0.0.1:18745"):SCRIPT.index('status=$(curl --noproxy', SCRIPT.index("verify_first_page()"))]
# The test substitutes only paths that require root or the Ubuntu interpreter.
GUARD = GUARD.replace('/run/nexus-console-check.', './nexus-console-check.').replace('/usr/bin/python3 ', '"$PYTHON" ')
MOCK = r"""
set -euo pipefail
target=$1
revision=$2
curl() {
    local output url= response=home cap=
    while (( $# )); do
        if [[ $1 = --output ]]; then shift; output=$1; fi
        if [[ $1 = --max-filesize ]]; then shift; cap=$1; fi
        url=$1
        shift
    done
    case "$url" in
        http://127.0.0.1:18745/) response=home ;;
        http://127.0.0.1:18745/risk-screen.js) response=js ;;
        "http://127.0.0.1:18745/risk-screen.js$RISK_PIN") response=versioned ;;
        *) return 22 ;;
    esac
    printf '%s\n' "$response" >>calls
    [[ $cap -gt 0 ]] || return 2
    cat "$response" >"$output"
    if [[ $response = home ]]; then
        printf '%s' "$HTTP_STATUS"
        return "$CURL_RC"
    fi
    printf 200
}
"""


class InstallerHome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.revision = sha((APP / "SHA256SUMS").read_bytes())
        cls.home = console_assets.expected_home(APP, cls.revision)
        cls.raw = (APP / "index.html").read_bytes()
        cls.js = (APP / "risk-screen.js").read_bytes()
        cls.pin = b"?v=" + sha(cls.js)[:12].encode("ascii")
        cls.bash = "bash" if os.name == "posix" else r"C:\Program Files\Git\bin\bash.exe"

    def probe(self, success, home=None, js=None, versioned=None, revision=None, status=200, curl_rc=0):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            tmp = Path(folder)
            (tmp / "home").write_bytes(self.home if home is None else home)
            (tmp / "js").write_bytes(self.js if js is None else js)
            (tmp / "versioned").write_bytes(self.js if versioned is None else versioned)
            env = dict(os.environ, RISK_PIN=self.pin.decode(), PYTHON=Path(sys.executable).as_posix(), HTTP_STATUS=str(status), CURL_RC=str(curl_rc))
            env.pop("BASH_ENV", None)
            result = subprocess.run([self.bash, "--noprofile", "--norc", "-c", MOCK + GUARD,
                                     "check", APP.as_posix(), revision or self.revision],
                                    cwd=tmp, capture_output=True, env=env, timeout=20)
            self.assertEqual(result.returncode, 0 if success else 1, result.stderr)
            if success:
                self.assertEqual((tmp / "calls").read_text().splitlines(), ["home", "js", "versioned"])
            else:
                self.assertIn(b"redimo-nexus.", result.stderr)
            self.assertFalse(list(tmp.glob("nexus-console-check.*")), result.stderr)

    def test_registered_only(self):
        names = ["code.js", "a.css", "console-en.json", "code.py", "conf.json", "n.js/a.js"]
        manifest = b"".join(("a"*64 + "  " + name + "\n").encode() for name in names)
        _, digests = console_assets.public_assets(manifest)
        self.assertEqual(set(digests), {"/code.js", "/a.css", "/console-en.json"})
        body = b"""<script src="/code.js"></script><a href='a.css'><a href='code.py'><a href='conf.json'>"""
        self.assertEqual(console_assets.versioned_html(body, digests),
                         b"""<script src="/code.js?v=aaaaaaaaaaaa"></script><a href='a.css?v=aaaaaaaaaaaa'><a href='code.py'><a href='conf.json'>""")

    def test_exact(self):
        self.assertIn(b"risk-screen.js" + self.pin, self.home)
        self.assertNotEqual(self.raw, self.home)
        self.probe(True)

    def test_raw(self):
        self.probe(False, home=self.raw)

    def test_missing_pin(self):
        self.probe(False, home=self.home.replace(self.pin, b"", 1))

    def test_wrong_pin(self):
        other = b"?v=" + (b"0" if self.pin[3:4] != b"0" else b"1") + self.pin[4:]
        self.probe(False, home=self.home.replace(self.pin, other, 1))

    def test_changed_html(self):
        self.probe(False, home=self.home + b"<!-- unexpected -->")

    def test_changed_risk_screen(self):
        self.probe(False, js=self.js + b"\n")

    def test_changed_versioned_js(self):
        changed = bytes([self.js[0] ^ 1]) + self.js[1:]
        self.probe(False, versioned=changed)

    def test_generator_with_wrong_risk_pin(self):
        broken = self.home.replace(self.pin, b"?v=badpin", 1)
        with patch.object(console_assets, "versioned_html", return_value=broken):
            with self.assertRaisesRegex(ValueError, "Unexpected risk script link"):
                console_assets.expected_home(APP, self.revision)

    def test_generator_with_comment_only(self):
        fake = b'<!-- <script src="/risk-screen.js' + self.pin + b'"></script> -->'
        with patch.object(console_assets, "versioned_html", return_value=fake):
            with self.assertRaisesRegex(ValueError, "Unexpected risk script link"):
                console_assets.expected_home(APP, self.revision)

    def test_empty_home(self):
        self.probe(False, home=b"")

    def test_empty_js(self):
        self.probe(False, js=b"")

    def test_risk_js_changed_on_disk(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            tmp = Path(folder)
            for name in ("SHA256SUMS", "index.html"):
                (tmp / name).write_bytes((APP / name).read_bytes())
            (tmp / "risk-screen.js").write_bytes(self.js + b"\n")
            with self.assertRaisesRegex(ValueError, "Invalid risk script"):
                console_assets.expected_home(tmp, self.revision)

    def test_redirect(self):
        self.probe(False, status=302)

    def test_curl_failure_even_with_complete_body(self):
        self.probe(False, curl_rc=28)

    def test_wrong_manifest(self):
        self.probe(False, revision="0"*64)


if __name__ == "__main__":
    unittest.main()
