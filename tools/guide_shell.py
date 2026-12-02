# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Render public pages inside the product shell, without loading workspace services."""
from html import escape
import re


def replace_slot(html, name, content):
    start, end = f"<!-- nexus:{name} -->", f"<!-- /nexus:{name} -->"
    if html.count(start) != 1 or html.count(end) != 1:
        raise ValueError(f"Product shell must define the {name} slot exactly once")
    before, remaining = html.split(start)
    _, after = remaining.split(end)
    return before + content + after


def shell_styles(files):
    source = files["index.html"].decode()
    tags = re.findall(r"<link\b[^>]+>", source.partition("</head>")[0])
    names = [re.search(r'href="/([^"]+)"', tag)[1] for tag in tags if 'rel="stylesheet"' in tag]
    import base64

    # Chromium treats masks as CORS images; sibling files have opaque origins under file://.
    # Keep normal same-origin requests over HTTP and embed only the mask materials offline.
    materials = {}
    mask_property = re.compile(r"((?:(?:-webkit-)?mask(?:-image)?|--head-brand-art)\s*:\s*)([^;}]+)")
    local_url = re.compile(r'''url\((["']?)([a-zA-Z0-9._-]+)\1\)''')

    def mask_value(declaration):
        def replace_url(match):
            asset = match[2]
            suffix = asset.rsplit(".", 1)[-1]
            mime = {"svg": "image/svg+xml", "webp": "image/webp"}.get(suffix)
            if not mime or asset not in files:
                raise ValueError(f"Unknown guide mask material: {asset}")
            variable = "--guide-mask-" + asset.replace(".", "-")
            if variable not in materials:
                encoded = base64.b64encode(files[asset]).decode("ascii")
                materials[variable] = f'{variable}:url("data:{mime};base64,{encoded}")'
            return f"var({variable},{match[0]})"
        return declaration[1] + local_url.sub(replace_url, declaration[2])

    parts = []
    for name in names:
        css = files[name].decode("utf-8-sig").replace("\r\n", "\n")
        css = re.sub(r'''url\((["']?)/(?!/)''', r"url(\1", css)
        parts.append(mask_property.sub(mask_value, css))
    parts.append("html[data-guide-local]{" + ";".join(materials.values()) + "}")
    return ("\n".join(parts) + "\n").encode()


def shell_page(files, title, content):
    source = files["index.html"].decode("utf-8").replace("\r\n", "\n")
    body = source[source.index("<body "):source.index("</body>") + len("</body>")]
    body = replace_slot(body, "page", '<article id="obsah" class="nx-guide-article nx-reading" lang="sk">' + content + '</article>')
    body = replace_slot(body, "scripts", '<script defer src="guide-scene.js"></script>')
    body = body.replace('class="redimo-studio nexus-console" data-risk-pending', 'class="redimo-studio nexus-console nx-guide"')
    body = re.sub(r'(<nav class="nx-guide-nav".*?</nav>)', lambda m: m[0].replace(' target="_blank" rel="noopener"', ''), body, flags=re.S)
    body = body.replace('href="#content"', 'href="#obsah"')
    body = body.replace('href="/source"', 'data-guide-source href="guide-source.html"')
    body = re.sub(r'(src|href)="/(?!/)', r'\1="', body)
    # The full product lists installed console catalogues. The distributed handbook has a Slovak edition.
    def language_item(match):
        if 'data-page-language="sk"' not in match[0]:
            return ""
        return match[0].replace(' hidden=""', '').replace('href="#sk"', 'href="#obsah"')
    body = re.sub(r'<li\b[^>]*>\s*<a\b[^>]*data-page-language="[^"]+"[^>]*>.*?</a>\s*</li>', language_item, body, flags=re.S)
    body = body.replace('</ul> </section> </details> </redimo-page-language>',
                        '</ul><p lang="sk">Toto vydanie návodu je v slovenčine.</p> </section> </details> </redimo-page-language>', 1)
    head = (f'<!doctype html>\n<html lang="sk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)} · Redimo Nexus</title><link rel="icon" href="redimo-znak.webp">'
            '<meta name="color-scheme" content="light dark"><script src="theme-init.js"></script><script src="guide-controls.js"></script>'
            '<link rel="stylesheet" href="guide-studio.css"><link rel="stylesheet" href="start-guide.css"></head>')
    return (head + body + '</html>\n').encode()
