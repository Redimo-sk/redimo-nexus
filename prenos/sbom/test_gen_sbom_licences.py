#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""2001516: licences of downloaded clients, models and samples in the SBOM follow the review of the lawyer 2001182.

A synthetic release tree (no network, standard library only) checks that a verified licence is written only for the
exact version it was read for, with its evidence; that installer and download names give one component; that the
Gemini version comes from its adapter pin, never as "$version"; that Meta muse is listed; that the piano samples are
"public domain as declared", not CC0; and that Antigravity carries Google's terms as a LicenseRef.
Usage: python3 -B prenos/sbom/test_gen_sbom_licences.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("gen_sbom", HERE / "gen_sbom.py")
gen_sbom = importlib.util.module_from_spec(spec)
sys.modules["gen_sbom"] = gen_sbom
spec.loader.exec_module(gen_sbom)

FILES = {
    "install-gemini.sh": (
        "#!/usr/bin/env bash\n"
        'adapter="$(cd -- "$(dirname -- "$0")" && pwd)/gemini_native.py"\n'
        'pin=$(/usr/bin/python3 -IB "$adapter" --pin)\n'
        'read -r version bundle_hash tree_hash <<< "$pin"\n'
        'fetch "https://github.com/google-gemini/gemini-cli/releases/download/v$version/gemini-cli-bundle.zip" bundle.zip\n'
    ),
    "gemini_native.py": 'VERSION = "0.72.1"\n',
    "install-groq.sh": (
        "#!/usr/bin/env bash\nversion=1.0.2\n"
        'curl -fLsS "https://registry.npmjs.org/groq-code-cli/-/groq-code-cli-$version.tgz" -o groq.tgz\n'
    ),
    "install-qwen.sh": (
        "#!/usr/bin/env bash\nversion=0.29.2\n"
        'curl -fLsS "https://github.com/QwenLM/qwen-code/releases/download/v$version/qwen-code-linux-x64.tar.gz" -o q.tgz\n'
    ),
    "install-grok.sh": (
        "#!/usr/bin/env bash\nversion=1.0.99\n"
        'curl -fLsS "https://x.ai/cli/grok-$version-linux-x86_64" -o grok\n'
    ),
    "install-vector.sh": (
        "#!/usr/bin/env bash\n"
        'curl -fLsS "https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/'
        'e8f8c211226b894fcb81acc59f3b34ba3efd5f42/model.safetensors" -o m\n'
    ),
    "install-dictation.sh": (
        "#!/usr/bin/env bash\n"
        'curl -fLsS "https://huggingface.co/dropbox-dash/faster-whisper-large-v3-turbo/resolve/'
        '0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf/model.bin" -o m\n'
    ),
    "meta_native.py": (
        'VERSION = "1.4.25-R9361.1"\nSIZE = 468724056\n'
        'SHA256 = "c1b728fb9732503c5e1869e3ad2f2c9bdb5b2638fb4cf398d6e2c46aa6d8f94a"\n'
        'URL = ("https://lookaside.facebook.com/lookaside/muse/download/"\n'
        '       f"?channel=muse&version={VERSION}&file=muse-x86-linux")\n'
    ),
    "THEME-NOTICES.txt": (
        "Notices\n\nThe piano bank uses recordings of the Splendid Grand Piano by AKAI.\n"
        "Versilian Community Sample Library (CC0).\n"
    ),
}


def build(files: dict[str, str]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        base = root / "foundation"
        base.mkdir()
        sums = []
        for name, text in files.items():
            (base / name).write_text(text, encoding="utf-8")
            sums.append(f"{hashlib.sha256(text.encode('utf-8')).hexdigest()}  {name}")
        (base / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
        bom, _ = gen_sbom.build_bom(root, None)
        return json.loads(json.dumps(bom))


def find(bom: dict, kind: str, name: str) -> list[dict]:
    return [c for c in bom["components"] if c["type"] == kind and c["name"] == name]


def props(component: dict) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for item in component.get("properties", []):
        result.setdefault(item["name"], []).append(item["value"])
    return result


def licences(component: dict) -> list[str]:
    return [item.get("expression") or item["license"].get("id") or item["license"].get("name")
            for item in component["licenses"]]


class Licences(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bom = build(FILES)

    def one(self, kind: str, name: str) -> dict:
        found = find(self.bom, kind, name)
        self.assertEqual(len(found), 1, f"{kind} {name}: {[c.get('version') for c in found]}")
        return found[0]

    def test_gemini_version_from_adapter_pin(self) -> None:
        gemini = self.one("application", "gemini-cli")
        self.assertEqual(gemini.get("version"), "0.72.1")
        self.assertEqual(licences(gemini), ["Apache-2.0"])
        self.assertEqual(gemini.get("purl"), "pkg:github/google-gemini/gemini-cli@v0.72.1")
        self.assertIn("redimo:licence-evidence", props(gemini))
        self.assertFalse([c for c in self.bom["components"] if "$" in c.get("version", "")])
        self.assertFalse(find(self.bom, "application", "gemini"))

    def test_installer_and_download_names_merge(self) -> None:
        for name, version, licence in (("groq-code-cli", "1.0.2", "MIT"), ("qwen-code", "0.29.2", "Apache-2.0")):
            component = self.one("application", name)
            self.assertEqual((component.get("version"), licences(component)), (version, [licence]))
        self.assertFalse(find(self.bom, "application", "groq"))
        self.assertFalse(find(self.bom, "application", "qwen"))

    def test_other_version_keeps_noassertion(self) -> None:
        grok = self.one("application", "grok")
        self.assertEqual(grok.get("version"), "1.0.99")
        self.assertEqual(licences(grok), ["NOASSERTION"])
        self.assertEqual(props(grok).get("redimo:licence-verified-version"), ["1.0.98"])
        self.assertNotIn("redimo:licence-review", props(grok))

    def test_models(self) -> None:
        minilm = self.one("library", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
        self.assertEqual(licences(minilm), ["Apache-2.0"])
        whisper = self.one("library", "dropbox-dash/faster-whisper-large-v3-turbo")
        self.assertEqual(licences(whisper), ["MIT"])
        ancestor = whisper["pedigree"]["ancestors"][0]
        self.assertEqual((ancestor["name"], ancestor["licenses"]), ("openai/whisper-large-v3-turbo", [{"license": {"id": "MIT"}}]))

    def test_meta_muse_listed(self) -> None:
        muse = self.one("application", "muse")
        self.assertEqual((muse.get("version"), licences(muse)), ("1.4.25-R9361.1", ["NOASSERTION"]))
        p = props(muse)
        self.assertEqual(p["redimo:licence-note"], ["downloaded by the user's server; Meta terms apply"])
        self.assertTrue(p["redimo:download-url"][0].startswith("https://lookaside.facebook.com/lookaside/muse/download/"))
        self.assertIn("version=1.4.25-R9361.1", p["redimo:download-url"][0])
        self.assertEqual(muse["hashes"][0]["content"], "c1b728fb9732503c5e1869e3ad2f2c9bdb5b2638fb4cf398d6e2c46aa6d8f94a")

    def test_piano_public_domain_claimed(self) -> None:
        piano = self.one("library", "Splendid Grand Piano samples")
        self.assertEqual(piano["licenses"], [{"expression": "LicenseRef-PublicDomain-claimed"}])
        self.assertIn("Public Domain samples by AKAI", props(piano)["redimo:licence-evidence"][0])
        self.assertNotIn("CC0", json.dumps(piano["licenses"]))
        self.assertEqual(licences(self.one("library", "Versilian Community Sample Library")), ["CC0-1.0"])

    def test_antigravity_terms(self) -> None:
        files = dict(FILES)
        files["install-antigravity.sh"] = (
            "#!/usr/bin/env bash\n"
            'curl -fLsS "https://storage.googleapis.com/antigravity-public/antigravity-cli/1.5.26-x/cli_linux_x64.tar.gz" -o a\n'
        )
        antigravity = find(build(files), "application", "Google Antigravity CLI")
        self.assertEqual(len(antigravity), 1)
        self.assertEqual(antigravity[0]["licenses"], [{"expression": "LicenseRef-Google-Antigravity-Terms"}])

    def test_vcsl_piano_replaces_splendid(self) -> None:
        files = dict(FILES)
        files["THEME-NOTICES.txt"] = (
            "Notices\n\nThe harp bank uses Folk Harp recordings from the Versilian Community Sample Library.\n\n"
            "The piano bank uses recordings from the Versilian Community Sample Library (VCSL) by Versilian Studios LLC. "
            "Grand Piano, Steinway B (VCSL folder name). The recordings have been trimmed, retuned, normalized and "
            "converted to mono MP3. Source: https://github.com/sgossner/VCSL/tree/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e. "
            "License: CC0-1.0 (see CC0-VCSL.txt).\n"
        )
        bom = build(files)
        self.assertFalse(find(bom, "library", "Splendid Grand Piano samples"))
        self.assertNotIn("PublicDomain-claimed", json.dumps(bom))
        piano = find(bom, "library", "VCSL Grand Piano, Steinway B")
        self.assertEqual(len(piano), 1)
        piano = piano[0]
        url = "https://github.com/sgossner/VCSL/tree/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e"
        self.assertEqual((piano["version"], licences(piano)), ("c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e", ["CC0-1.0"]))
        self.assertEqual(piano["supplier"], {"name": "Versilian Studios LLC"})
        self.assertEqual(piano["externalReferences"], [{"type": "vcs", "url": url}])
        self.assertEqual(props(piano)["redimo:vcsl-folder"], ["Grand Piano, Steinway B"])
        self.assertEqual(licences(find(bom, "library", "Versilian Community Sample Library")[0]), ["CC0-1.0"])

    def test_unresolved_version_not_written(self) -> None:
        files = {"install-x.sh": '#!/usr/bin/env bash\ncurl -fLsS "https://github.com/acme/tool/releases/download/v$ver/t.zip"\n'}
        tool = find(build(files), "application", "tool")
        self.assertEqual(len(tool), 1)
        self.assertNotIn("version", tool[0])
        self.assertEqual(props(tool[0]).get("redimo:version-unresolved"), ["$ver"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
