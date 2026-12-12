# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Public resources shared by the console and the offline installer check."""
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import re
import sys

ASSET_LINK = re.compile(rb'''((?:src|href)=(["']))(/?)([A-Za-z0-9._-]+)(\2)''')

def versioned_html(body, digests):
    """Return the HTML with links to known assets carrying ?v=<first 12 hex of the digest>."""
    def link(match):
        digest = digests.get("/" + match[4].decode("ascii"))
        if digest is None:
            return match[0]
        return match[1] + match[3] + match[4] + b"?v=" + digest[:12].encode("ascii") + match[5]
    return ASSET_LINK.sub(link, body)


def public_assets(manifest):
    """Build the console's route and digest tables from one release inventory."""
    # Expose only shipped UI resources. Source archive contents use their separate route.
    asset_types = {".js":"text/javascript", ".css":"text/css", ".webp":"image/webp",
                   ".svg":"image/svg+xml", ".woff2":"font/woff2", ".png":"image/png", ".wav":"audio/wav", ".mp3":"audio/mpeg"}
    files = {"/":("index.html","text/html"), "/start":("START.html","text/html"), "/start.md":("START.md","text/plain")}
    for guide in ("START.html", "START-PC.html", "START-VM.html", "KLUCE.html", "VECTOR.html", "VAULT.html"):
        files["/" + guide] = (guide, "text/html")
    asset_digests = {}
    for line in manifest.decode("ascii").splitlines():
        digest, name = line.split("  ",1)
        mime = asset_types.get(Path(name).suffix)
        if name in ("harfa-banka-v1.json","klavir-banka-v1.json") or re.fullmatch(r"console-[a-z]{2,8}\.json", name):
            mime = "application/json"
        if mime and re.fullmatch(r"[a-zA-Z0-9._-]+",name):
            files["/"+name] = (name,mime)
            if re.fullmatch(r"[0-9a-f]{64}", digest):
                asset_digests["/"+name] = digest
    return files, asset_digests


class RiskScript(HTMLParser):
    """Check a real script element independently of the link substitution."""
    def __init__(self):
        super().__init__()
        self.sources = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            for key, value in attrs:
                if key == "src" and value and value.partition("?")[0] in ("risk-screen.js", "/risk-screen.js"):
                    self.sources.append(value)


def expected_home(root, revision):
    """Derive the exact body of GET / from the previously verified installation."""
    manifest = (root / "SHA256SUMS").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != revision:
        raise ValueError("Unexpected release inventory")
    files, digests = public_assets(manifest)
    index = files["/"][0]
    body = (root / index).read_bytes()
    index_entry = hashlib.sha256(body).hexdigest().encode() + b"  " + index.encode()
    if not body or manifest.splitlines().count(index_entry) != 1:
        raise ValueError("Invalid console home page")
    expected = versioned_html(body, digests)
    script = (root / "risk-screen.js").read_bytes()
    actual_digest = hashlib.sha256(script).hexdigest()
    if not script or digests.get("/risk-screen.js") != actual_digest:
        raise ValueError("Invalid risk script")
    check = RiskScript()
    check.feed(expected.decode("utf-8"))
    check.close()
    if check.sources != ["/risk-screen.js?v=" + actual_digest[:12]]:
        raise ValueError("Unexpected risk script link")
    return expected


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: console_assets.py RELEASE_MANIFEST_SHA256")
    sys.stdout.buffer.write(expected_home(Path(__file__).resolve().parent, sys.argv[1]))
