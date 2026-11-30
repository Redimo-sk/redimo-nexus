# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Catalogue coverage and a browser-free check for API fields rendered as text."""

import ast
from dataclasses import dataclass
import json
from pathlib import Path
import re
import unittest

CONSOLE = Path(__file__).resolve().parents[1]
LOCALES = ("sk", "cs", "en")

# Terminal fields that contain human labels or numeric values. Codes, identifiers
# and timestamps have to go through the catalogue or a formatter.
TEXT_FIELDS = frozenset({
    "name", "display_name", "label", "title", "description", "product",
    "plan_label", "plan_name", "version",
    "length", "size", "within_days", "checklists", "tasks", "pve_vmid",
})
# Literal interface addresses in the device detail.
TEXT_PATHS = frozenset({"i.mac"})
FORMATTERS = frozenset({
    "codeText", "codeEl", "sourceEl",
    "fmt.num", "fmt.pct", "fmt.money", "fmt.time", "fmt.date", "timeEl",
    "seatName", "subscriptionName",
})

# A small lexer for the expressions used to populate console text. Tokenising
# first keeps comments, quotes, optional chaining and nested arguments from
# confusing the check. This is a regression guard for rendering, not a JS parser.
JS_TOKEN = re.compile(
    r"(?P<skip>\s+|//[^\n]*|/\*[\s\S]*?\*/)"
    r"|(?P<literal>(?P<quote>[\"'])(?:\\[\s\S]|(?!(?P=quote))[^\\\n])*(?P=quote)|\x60(?:\\[\s\S]|[^\\\x60])*\x60)"
    r"|/(?:\\.|\[(?:\\.|[^\]\\])*\]|[^/\n\\])+/[dgimsuvy]*(?![\w$])"
    r"|[A-Za-z_$][\w$]*|\?\.|\?\?|\|\||&&|===|!==|=>|[^\s]"
)
IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*\Z")


@dataclass
class Token:
    text: str
    offset: int
    items: list | None = None


def js_groups(source):
    root = []
    parents = [root]
    for match in JS_TOKEN.finditer(source):
        if match.lastgroup == "skip":
            continue
        value = match[0]
        if value in ("(", "[", "{"):
            node = Token(value, match.start(), [])
            parents[-1].append(node)
            parents.append(node.items)
        elif value in (")", "]", "}") and len(parents) > 1:
            parents.pop()
        else:
            parents[-1].append(Token(value, match.start()))
    return root


def chunks(tokens, separators):
    start = 0
    for i, token in enumerate(tokens):
        if token.text in separators:
            yield tokens[start:i]
            start = i + 1
    yield tokens[start:]


def visible_fields(tokens):
    for i, token in enumerate(tokens):
        if token.text != "?":
            continue
        depth = 1
        for j in range(i + 1, len(tokens)):
            depth += (tokens[j].text == "?") - (tokens[j].text == ":")
            if not depth:
                yield from visible_fields(tokens[i + 1:j])
                yield from visible_fields(tokens[j + 1:])
                return

    for part in chunks(tokens, {",", "||", "??"}):
        # The left operands of a short-circuit AND only control visibility.
        part = list(chunks(part, {"&&"}))[-1]
        pos = 0
        while pos < len(part):
            token = part[pos]
            pos += 1
            if token.items is not None:
                yield from visible_fields(token.items)
            elif token.text.startswith("`"):
                for interpolation in re.findall(r"\$\{([^{}]*)\}", token.text):
                    yield from visible_fields(js_groups(interpolation))
            elif IDENTIFIER.fullmatch(token.text):
                path = [token.text]
                while pos < len(part):
                    if (part[pos].text in (".", "?.") and pos + 1 < len(part)
                            and IDENTIFIER.fullmatch(part[pos + 1].text)):
                        path.append(part[pos + 1].text)
                        pos += 2
                    elif part[pos].text == "[" or (part[pos].text == "?." and pos + 1 < len(part) and part[pos + 1].text == "["):
                        if part[pos].text == "?.":
                            pos += 1
                        index = part[pos].items
                        path.append(index[0].text[1:-1] if len(index) == 1 and index[0].text.startswith(('"', "'")) else "[computed]")
                        pos += 1
                    else:
                        break
                if pos < len(part) and part[pos].text == "(":
                    args = part[pos].items
                    pos += 1
                    if ".".join(path) in FORMATTERS:
                        continue
                    if path == ["t"]:
                        for values in list(chunks(args, {","}))[1:]:
                            yield from visible_fields(values)
                        continue
                    yield from visible_fields(args)
                    path.pop()  # Method calls expose their receiver, not the method name.
                if len(path) > 1:
                    yield ".".join(path)


def untranslated_text(source):
    def inspect(tokens):
        for i, token in enumerate(tokens):
            if token.items is not None:
                yield from inspect(token.items)
            if i + 1 >= len(tokens):
                continue
            following = tokens[i + 1].text
            text_attribute = token.text in ('text', '"text"', "'text'") and following == ":"
            text_assignment = (following == "="
                               and ((token.text == "textContent" and i > 0 and tokens[i - 1].text == ".")
                                    or (token.text == "[" and [x.text for x in token.items] in (['"textContent"'], ["'textContent'"]))))
            if not (text_attribute or text_assignment):
                continue
            expression = next(chunks(tokens[i + 2:], {",", ";"}))
            for path in sorted(set(visible_fields(expression))):
                if path not in TEXT_PATHS and path.rsplit(".", 1)[-1] not in TEXT_FIELDS:
                    yield source.count("\n", 0, token.offset) + 1, path

    return list(inspect(js_groups(source)))


def branch_strings(expr):
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        yield expr.value
    elif isinstance(expr, ast.IfExp):
        yield from branch_strings(expr.body)
        yield from branch_strings(expr.orelse)
    elif isinstance(expr, ast.BoolOp):
        for value in expr.values:
            yield from branch_strings(value)


def core_state_codes():
    tree = ast.parse((CONSOLE.parent / "core" / "nexus_core.py").read_text(encoding="utf-8"))
    codes = {"freshness": set(), "reason": set()}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "freshness":
            for part in ast.walk(node):
                if isinstance(part, ast.Return):
                    codes["freshness"].update(branch_strings(part.value))
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value in codes:
                    codes[key.value].update(branch_strings(value))
        elif isinstance(node, ast.keyword) and node.arg in codes:
            codes[node.arg].update(branch_strings(node.value))
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                key = None
                if isinstance(target, ast.Name):
                    key = target.id
                elif isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant):
                    key = target.slice.value
                if key in codes:
                    codes[key].update(branch_strings(node.value))
    return codes


class LocalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogues = {locale: json.loads((CONSOLE / "i18n" / f"{locale}.json").read_text(encoding="utf-8"))
                          for locale in LOCALES}

    def test_console_catalogues_have_identical_keys(self):
        expected = self.catalogues["sk"].keys()
        for locale in LOCALES[1:]:
            with self.subTest(locale=locale):
                self.assertEqual(self.catalogues[locale].keys(), expected)

    def test_core_freshness_and_reasons_have_translations(self):
        for field, codes in core_state_codes().items():
            self.assertTrue(codes, field)
            for locale, catalogue in self.catalogues.items():
                with self.subTest(field=field, locale=locale):
                    missing = [code for code in sorted(codes) if not catalogue.get(f"value.{field}.{code}", "").strip()]
                    self.assertEqual(missing, [])
                    if field == "freshness":
                        for code in ("fresh", "stale", "unverified_24h"):
                            self.assertIn("{when}", catalogue[f"value.freshness.{code}"])

    def test_api_fields_are_not_written_to_text_directly(self):
        source = (CONSOLE / "static" / "app.js").read_text(encoding="utf-8")
        problems = [f"app.js:{line}: {path}" for line, path in untranslated_text(source)]
        self.assertFalse(problems, "\n" + "\n".join(problems))

    def test_text_guard_recognizes_translated_and_raw_values(self):
        for expression in (
            "row.kind", "row?.status?.value", 'row["source_ref"]', 'row?.["novel_code"]',
            '" · " + (row.window_kind || "")', "`value: ${row.error_code}`",
            "row.enabled ? row.freshness : row.display_name", "String(row.reason)",
            't("warning", {value: row.reason})',
        ):
            with self.subTest(raw=expression):
                self.assertTrue(untranslated_text('h("span", { text: ' + expression + " })"))
                self.assertTrue(untranslated_text("node.textContent = " + expression + ";"))
                self.assertTrue(untranslated_text('node["textContent"] = ' + expression + ";"))
        for expression in (
            "row.display_name", 'row.status ? t("ready") : fmt.num(row.count)',
            'codeEl("kind", row.kind)', 't("verified", {when: fmt.time(row.measured_at)})',
        ):
            with self.subTest(translated=expression):
                self.assertFalse(untranslated_text('h("span", { text: ' + expression + " })"))


if __name__ == "__main__":
    unittest.main()
