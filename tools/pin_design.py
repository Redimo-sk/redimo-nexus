#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Pin the REDIMO design manual into the console theme folder.

Input is a built copy of the production web site (the files a browser receives) and the commit it was built from.
The tool takes, without redrawing anything:
- the shared layout style sheet that the reference page links first (tokens, header, footer, buttons, controls,
  the three themes light, dark and high contrast), with its font and image addresses made relative;
- the fonts (woff2) and the brand images that this style sheet and the header use;
- the theme start script and the compiled scripts of the theme switch and of the header menu, unchanged;
- two fragments of the reference page's header: the brand link and the theme switch.
It writes manifest.json with the revision, the source path and sha256 of every source file, the sha256 of every
written file and the transformation applied. Running it again on the same input gives the same output, so a test
can prove that the package equals production. Console-specific extensions live beside the package and are listed
separately from the production manifest.

Usage: pin_design.py --site DIR --revision SHA40 [--page pravne/reklamacny-poriadok/index.html] --out console/static/theme/redimo
       pin_design.py --verify --out console/static/theme/redimo     (hashes of the written files against the manifest)
"""
import argparse
import hashlib
import json
import os
import re
import sys

LAYOUT_LINK = re.compile(r'<link rel="stylesheet" href="(/_astro/[A-Za-z0-9_.@\-]+\.css)">')
SCRIPT = re.compile(r'<script(?: type="module")? src="(/[A-Za-z0-9_./@\-]+\.js)"></script>')
URL = re.compile(r"url\((/[A-Za-z0-9_./@\-]+)\)")
WOFF_SRC = re.compile(r",?\s*url\(fonts/[A-Za-z0-9_.@\-]+\.woff\) format\(\"woff\"\)")
WANTED_SCRIPTS = (("theme-init.js", re.compile(r"^/scripts/theme-init\.js$"), "head"),
                  ("theme-toggle.js", re.compile(r"^/_astro/ThemeToggle\.astro_astro_type_script_index_0_lang\.[A-Za-z0-9_\-]+\.js$"), "body"),
                  ("header.js", re.compile(r"^/_astro/Header\.astro_astro_type_script_index_0_lang\.[A-Za-z0-9_\-]+\.js$"), "body"))
FONT_LICENSES = (("OFL-InstrumentSans.txt", "obraz/redimo-vyvoj/pismo/OFL-InstrumentSans.txt"),)
CONSOLE_EXTENSIONS = {"navigation.svg"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(site, rel):
    with open(os.path.join(site, rel.lstrip("/")), "rb") as f:
        return f.read()


def target_for(url):
    """Where a production address lands in the package (relative to the theme folder)."""
    name = url.rsplit("/", 1)[1]
    if url.startswith("/_astro/") and name.endswith((".woff2", ".woff")):
        return "fonts/" + name
    if url.startswith("/obraz/redimo-vyvoj/pismo/"):
        return "fonts/" + name
    if url.startswith("/obraz/redimo-vyvoj/"):
        return "assets/" + name
    raise SystemExit("unexpected address in the layout style sheet: %s" % url)


def fragment(html, start, end_tag):
    i = html.find(start)
    if i < 0:
        raise SystemExit("fragment not found: %s" % start[:60])
    depth, pos = 0, i
    tag = end_tag.strip("</>")
    opener = re.compile(r"<%s\b|</%s>" % (tag, tag))
    for m in opener.finditer(html, i):
        depth += 1 if not m.group(0).startswith("</") else -1
        if depth == 0:
            pos = m.end()
            break
    return html[i:pos]


def pin(a):
    page = read(a.site, a.page).decode("utf-8")
    links = LAYOUT_LINK.findall(page)
    if not links:
        raise SystemExit("the reference page links no style sheet")
    layout_url = links[0]
    css_src = read(a.site, layout_url)
    files, sources = {}, []

    def add(target, data, source=None, source_data=None, transform="copy"):
        files[target] = data
        sources.append({"path": target, "sha256": sha(data), "source": source, "source_sha256": sha(source_data) if source_data is not None else None,
                        "transform": transform})

    css = css_src.decode("utf-8")
    used = sorted(set(URL.findall(css)))
    for u in used:
        t = target_for(u)
        if t.endswith(".woff"):
            continue  # every face also has woff2, which all supported browsers read
        data = read(a.site, u)
        add(t, data, u, data)
        css = css.replace("url(%s)" % u, "url(%s)" % t)
    css = css.replace("url(/_astro/", "url(fonts/")
    css = WOFF_SRC.sub("", css)
    left = [u for u in URL.findall(css) if u.startswith("/")]
    if left:
        raise SystemExit("absolute addresses left in the style sheet: %s" % left[:3])
    add("redimo-web.css", css.encode("utf-8"), layout_url, css_src,
        "addresses made relative (fonts/, assets/); woff sources dropped because every face has woff2")

    scripts = SCRIPT.findall(page)
    picked = {}
    for out, rx, where in WANTED_SCRIPTS:
        hit = [s for s in scripts if rx.match(s)]
        if len(hit) != 1:
            raise SystemExit("script for %s not found exactly once on the reference page" % out)
        data = read(a.site, hit[0])
        add(out, data, hit[0], data)
        picked[out] = where

    header = fragment(page, '<header role="banner"', "</header>")
    brand = fragment(header, '<a href="/" class="rd-header__logo"', "</a>")
    toggle = fragment(header, '<div class="rd-theme-toggle"', "</div>")
    for name, frag in (("brand.html", brand), ("theme-toggle.html", toggle)):
        out = frag
        for u in sorted(set(re.findall(r'src="(/obraz/redimo-vyvoj/[A-Za-z0-9_.\-]+)"', frag))):
            t = target_for(u)
            if t not in files:
                data = read(a.site, u)
                add(t, data, u, data)
            out = out.replace('src="%s"' % u, 'src="{{THEME}}%s"' % t)
        out = out.replace('href="/"', 'href="{{BASE}}"')
        add("fragments/" + name, out.encode("utf-8"), a.page, page.encode("utf-8"),
            "fragment of the reference page header; image addresses -> {{THEME}}, home link -> {{BASE}}")
    for t, src in FONT_LICENSES:
        data = read(a.site, src)
        add("fonts/" + t, data, "/" + src, data)

    os.makedirs(a.out, exist_ok=True)
    for t, data in sorted(files.items()):
        p = os.path.join(a.out, t)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    theme = {"name": "redimo", "styles": ["redimo-web.css"], "head_scripts": ["theme-init.js"],
             "scripts": [s for s, w in picked.items() if w == "body"],
             "fragments": {"brand": "fragments/brand.html", "theme_toggle": "fragments/theme-toggle.html"},
             "brand": {"name": "REDIMO", "mark": "assets/redimo-znak.webp"}}
    with open(os.path.join(a.out, "theme.json"), "w", encoding="utf-8") as f:
        json.dump(theme, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    manifest = {"package": "REDIMO design manual (production)", "source_repository": "redimo-web", "revision": a.revision,
                "reference_page": a.page, "license": "AGPL-3.0-only (style sheets, scripts, theme files); CC BY 4.0 (graphics in assets/, design manual); SIL OFL 1.1 (fonts); marks: TRADEMARKS.md; see REUSE.toml",
                "attribution": "REDIMO design manual – Ing. Mgr. Milan Pleško – REDIMO",
                "files": sorted(sources, key=lambda s: s["path"])}
    with open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    total = sum(len(d) for t, d in files.items() if not t.startswith("fonts/"))
    print("pinned %d files from %s (%s), %d bytes without fonts" % (len(files), a.revision[:12], layout_url.rsplit("/", 1)[1], total))
    return 0


def verify(a):
    with open(os.path.join(a.out, "manifest.json"), encoding="utf-8") as f:
        m = json.load(f)
    bad = 0
    for e in m["files"]:
        p = os.path.join(a.out, e["path"])
        try:
            with open(p, "rb") as f:
                got = sha(f.read())
        except OSError:
            got = None
        if got != e["sha256"]:
            bad += 1
            print("MISMATCH %s" % e["path"])
    listed = {e["path"] for e in m["files"]} | {"manifest.json", "theme.json"} | CONSOLE_EXTENSIONS
    for d, _, names in os.walk(a.out):
        for n in names:
            rel = os.path.relpath(os.path.join(d, n), a.out).replace(os.sep, "/")
            if rel not in listed:
                bad += 1
                print("NOT IN MANIFEST %s" % rel)
    print("design package %s: %d files, %s" % (m["revision"][:12], len(m["files"]), "ok" if not bad else "%d problems" % bad))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--site")
    ap.add_argument("--revision")
    ap.add_argument("--page", default="pravne/reklamacny-poriadok/index.html")
    ap.add_argument("--out", required=True)
    ap.add_argument("--verify", action="store_true")
    a = ap.parse_args(argv)
    if a.verify:
        return verify(a)
    if not a.site or not re.fullmatch(r"[0-9a-f]{40}", a.revision or ""):
        ap.error("--site and a 40 character --revision are required")
    return pin(a)


if __name__ == "__main__":
    sys.exit(main())
