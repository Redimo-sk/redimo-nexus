#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Render the offline and served guides from the same sources (markdown-it-py 4.0.0)."""
from copy import copy
from html import escape
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit

from guide_shell import shell_page, shell_styles


def anchor(title):
    normalized = unicodedata.normalize("NFKD", title)
    ascii_title = normalized.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")


def render(files):
    from markdown_it import MarkdownIt
    from markdown_it.token import Token

    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    groups = []
    for token in md.parse(files["START.md"].decode("utf-8")):
        if token.type == "heading_open" and token.tag in ("h1", "h2"):
            groups.append([])
        groups[-1].append(token)
    sections = {group[1].content: group for group in groups}

    def starts(prefix):
        return next(key for key in sections if key.startswith(prefix))

    intro = starts("Začíname")
    physical = starts("1B.")
    virtual = starts("1A.")
    preparation = starts("Pred inštaláciou")
    delegate = starts("Ak tým")
    targets = {"VAULT.md": "VAULT.html", "VECTOR.md": "VECTOR.html"}
    products = {}
    # Historical release trees predate the public notice and retain their original shell.
    if b"#public-risk-actions" in files["app.js"]:
        # Render the first paint from exactly the text the personal consent API signs.
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
        try:
            from risk_consent import public_terms
        finally:
            sys.path.pop(0)
        statement, _ = public_terms(files["START.md"].decode("utf-8-sig"))
        paragraphs = "".join('<p><span class="rd-text-underlay">' + escape(part) + '</span></p>'
                             for part in re.split(r"\n\s*\n", statement))
        index, count = re.subn(r"(<!-- nexus:public-risk -->).*?(<!-- /nexus:public-risk -->)",
                               lambda match: match[1] + paragraphs + match[2],
                               files["index.html"].decode(), flags=re.S)
        if count != 1:
            raise ValueError("Missing or repeated first-use warning")
        products["index.html"] = index.encode()

    route_notes = {
        "START-PC.html": "Použi vyhradený počítač s prázdnym diskom.",
        "START-VM.html": "Použi virtuálny počítač na serveri Proxmox.",
    }

    def entry_choices(children):
        choices = []
        for i, child in enumerate(children):
            if child.type != "link_open":
                continue
            href = child.attrGet("href")
            end = next(j for j in range(i + 1, len(children)) if children[j].type == "link_close")
            link = md.renderer.renderInline(children[i:end + 1], md.options, {})
            choices.append(f'<li>{link}<span class="guide-choice-note"><span class="rd-text-underlay">'
                           f'{escape(route_notes[href])}</span></span></li>')
        install = anchor(starts("3."))
        return ('<ul class="guide-choices">' + "".join(choices) + '</ul>'
                '<p class="guide-ready"><span class="rd-text-underlay">'
                f'<a href="#{install}">Už mám Ubuntu Server 24.04 LTS. '
                'Prejsť na inštaláciu Nexusu</a></span></p>')

    def page(file, title, tokens, home=False):
        links = []
        for i, token in enumerate(tokens):
            if token.type == "heading_open":
                heading = tokens[i + 1].content
                token.attrSet("id", anchor(heading))
                if heading == "Spusti inštaláciu z Windows":
                    token.attrSet("data-guide-installer", "")
                if token.tag == "h2":
                    links.append((anchor(heading), heading))
            for child in token.children or []:
                if child.type == "link_open":
                    href = child.attrGet("href")
                    # Guides run from disk as well as a private origin. Absolute web references point outside the bundle.
                    url = urlsplit(href)
                    if url.netloc and url.scheme.lower() in ("", "http", "https"):
                        child.attrSet("target", "_blank")
                        child.attrSet("rel", "noopener noreferrer")
                    if href in route_notes:
                        child.attrSet("class", "rd-btn guide-route")
                        if home:
                            paragraph = tokens[i - 1]
                            if paragraph.type != "paragraph_open":
                                raise ValueError("Installation choices must share a paragraph")
                            paragraph.attrSet("class", "nx-intro-actions")
                    if href in targets:
                        child.attrSet("href", targets[href])
        # A tight Markdown list still contains paragraph tokens, even when it omits <p>.
        # Decorate the text run so the shared material follows the actual line breaks.
        decorated = list(tokens)
        for i, token in enumerate(tokens):
            if token.type != "inline" or not i or tokens[i - 1].type != "paragraph_open":
                continue
            if home and tokens[i - 1].attrGet("class") == "nx-intro-actions":
                decorated[i - 1] = Token("html_block", "", 0, content='<nav class="nx-entry-choices" aria-label="Výber spôsobu inštalácie">')
                decorated[i] = Token("html_block", "", 0, content=entry_choices(token.children or []))
                decorated[i + 1] = Token("html_block", "", 0, content="</nav>")
                continue
            run = copy(token)
            run.children = [Token("html_inline", "", 0, content='<span class="rd-text-underlay">'),
                            *(token.children or []), Token("html_inline", "", 0, content="</span>")]
            decorated[i] = run
        contents = md.renderer.render(decorated, md.options, {})
        contents = re.sub(r'(<h[1-3]\b[^>]*>)(.*?)(</h[1-3]>)',
                          r'\1<span class="rd-kristal">\2</span>\3', contents, flags=re.S)
        if home:
            lead, boundary, following = contents.partition('<h2')
            if not boundary:
                raise ValueError("The introduction must lead into the preparation guide")
            lead = lead.replace("Začíname s REDIMO Nexus</span>", "Začíname s <br><em>Redimo Nexus</em></span>", 1)
            contents = '<div class="nx-intro-lead">' + lead + '</div>' + boundary + following
        nav = ""
        if links and not home:
            items = "".join(f'<li><a href="#{ref}">{escape(label)}</a></li>' for ref, label in links)
            nav = f'<details class="guide-toc"><summary>Obsah tejto cesty</summary><ol>{items}</ol></details>'
        back = '' if home else '<a href="START.html">Vybrať inú cestu</a>'
        contents = back + nav + contents + '<p><a href="#obsah">Na začiatok stránky</a></p>'
        products[file] = shell_page(files, title, contents)

    opening = sections[intro]
    warning_start = next(i for i, t in enumerate(opening) if t.type == "blockquote_open")
    warning_end = next(i for i, t in enumerate(opening) if t.type == "blockquote_close")
    warning = opening[warning_start:warning_end + 1]
    choices = next(i for i, t in enumerate(opening) if any(
        c.type == "link_open" and c.attrGet("href") in route_notes for c in t.children or []))
    # Let readers pick their route before the preparatory material. The full warning
    # follows the choices and also opens both hardware-specific guides.
    intro_tokens = opening[:warning_start] + opening[warning_end + 1:choices + 2] + warning + opening[choices + 2:]
    home_sections = (preparation, delegate, starts("3."), starts("4."))
    page("START.html", "Začíname", intro_tokens + [t for name in home_sections for t in sections[name]], home=True)
    for selected, label, file in [
        (physical, "Inštalácia na PC alebo notebook", "START-PC.html"),
        (virtual, "Inštalácia VM na serveri", "START-VM.html"),
    ]:
        lead = md.parse("# " + label + "\n\n")
        lead.extend(warning)
        for heading, group in sections.items():
            if heading in (intro, preparation, delegate) or heading in (virtual, physical) and heading != selected:
                continue
            lead.extend(group)
        page(file, label, lead)
    keys = starts("Vytvor si vlastný kľúč")
    pair = starts("Spáruj notebook")
    page("KLUCE.html", "Kľúče a párovanie", md.parse("# Kľúče a párovanie\n\n") + sections[keys] + sections[pair])
    for source, file in targets.items():
        page(file, source.split(".")[0], md.parse(files[source].decode("utf-8")))
    status = ('<h1><span class="rd-kristal">Pripojenie k Nexusu</span></h1>'
              '<section aria-live="polite"><h2 data-connect-heading>Spustenie pripojenia</h2>'
              '<p data-connect-detail>Otvor Open-Nexus.vbs v rozbalenom priečinku.</p></section>'
              '<p><a href="KLUCE.html">Kľúče a párovanie notebooku</a></p>')
    products["PRIPOJENIE.html"] = shell_page(files, "Pripojenie", status)
    lan_form = (
        '<h1><span class="rd-kristal">Otvor svoj Nexus</span></h1>'
        '<p><span class="rd-text-underlay">Po dokončení inštalácie Ubuntu zobrazí spojovací údaj. '
        'Skopíruj celý riadok začínajúci https:// z konzoly svojho servera.</span></p>'
        '<form action="/connect" method="post"><label for="lan-profile">Spojovací údaj zo servera</label> '
        '<input id="lan-profile" name="profile" type="text" required maxlength="200" '
        'autocomplete="off" autocapitalize="off" spellcheck="false"> '
        '<button class="rd-btn" type="submit">Otvoriť Nexus</button></form>'
        '<p><a href="START.html">Návod pre PC, notebook a VM</a></p>')
    if "lan-entry.template" in files:
        template = files["lan-entry.template"].decode()
        if template.count("<!-- canonical-risk -->") != 1:
            raise ValueError("Missing or repeated LAN warning")
        lan_form = template.replace("<!-- canonical-risk -->", paragraphs)
    products["LAN.html"] = shell_page(files, "Prvé pripojenie", lan_form)
    products["guide-studio.css"] = shell_styles(files)
    return products


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "foundation"
    sources = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    for name, body in render(sources).items():
        (root / name).write_bytes(body)
