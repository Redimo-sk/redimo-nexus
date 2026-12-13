#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Offline CycloneDX 1.5 SBOM generator for an unpacked REDIMO Nexus release."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from urllib.parse import quote, urlsplit


TOOL_NAME = "gen_sbom.py"
TOOL_VERSION = "1.1.0"
NOASSERTION = "NOASSERTION"

# Licences of downloaded clients, models and bundled samples read from their primary sources (posudok Právnika
# 2001182, POSUDOK-licencie-klientov-v1-final-20261213; copies of the sources kept with it). A value applies only to
# the exact (type, name, version) it was read for: another version keeps NOASSERTION and names the verified version.
LICENCE_REVIEW = "posudok Právnika 2001182 (13. 12. 2026)"
VERIFIED_LICENCES: dict[tuple[str, str], dict[str, Any]] = {
    ("application", "gemini-cli"): {
        "version": "0.72.1", "licenses": ("Apache-2.0",), "purl": "pkg:github/google-gemini/gemini-cli@v0.72.1",
        "evidence": "https://raw.githubusercontent.com/google-gemini/gemini-cli/v0.72.1/LICENSE (sha256 58d1e17f…)",
        "note": "usage statistics are on by default in the client (privacy.usageStatisticsEnabled)",
    },
    ("application", "qwen-code"): {
        "version": "0.29.2", "licenses": ("Apache-2.0",), "purl": "pkg:github/QwenLM/qwen-code@v0.29.2",
        "evidence": "https://raw.githubusercontent.com/QwenLM/qwen-code/v0.29.2/LICENSE (sha256 55367b61…)",
    },
    ("application", "kimi-code"): {
        "version": "2.8.1", "licenses": ("MIT",),
        "evidence": "https://github.com/MoonshotAI/kimi-code tag @moonshot-ai/kimi-code@2.8.1, LICENSE (sha256 23cc68e1…)",
        "note": "licence of the source at the tag; further terms of the binary from code.kimi.com unverified",
    },
    ("application", "groq-code-cli"): {
        "version": "1.0.2", "licenses": ("MIT",), "purl": "pkg:npm/groq-code-cli@1.0.2",
        "evidence": "https://registry.npmjs.org/groq-code-cli/1.0.2 (license MIT); LICENSE at commit f754c095 (sha256 b10e694a…)",
    },
    ("library", "groq-mcp-server"): {
        "version": "34da4ef1f97c362eff5f02d297cee3aece112fb0", "licenses": ("MIT",),
        "purl": "pkg:github/groq/groq-mcp-server@34da4ef1f97c362eff5f02d297cee3aece112fb0",
        "evidence": "https://raw.githubusercontent.com/groq/groq-mcp-server/34da4ef1f97c362eff5f02d297cee3aece112fb0/LICENSE (sha256 a12bebe6…)",
    },
    ("library", "dropbox-dash/faster-whisper-large-v3-turbo"): {
        "version": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf", "licenses": ("MIT",),
        "purl": "pkg:huggingface/dropbox-dash/faster-whisper-large-v3-turbo@0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "evidence": "Hugging Face model card at 0a363e91 (license: mit, metadata only; no LICENSE file in the repository)",
        "ancestor": {"type": "library", "name": "openai/whisper-large-v3-turbo", "licenses": ("MIT",),
                     "evidence": "https://github.com/openai/whisper LICENSE (sha256 b5d65a59…)"},
    },
    ("library", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"): {
        "version": "e8f8c211226b894fcb81acc59f3b34ba3efd5f42", "licenses": ("Apache-2.0",),
        "purl": "pkg:huggingface/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2@e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
        "evidence": "Hugging Face model card at e8f8c211 (license: apache-2.0, metadata only; no LICENSE file in the repository)",
    },
    ("application", "grok"): {
        "version": "1.0.98", "licenses": (NOASSERTION,),
        "note": "source Apache-2.0 (xai-org/grok-build), binary terms unverified",
    },
    ("application", "Google Antigravity CLI"): {
        "version": "1.5.26", "licenses": ("LicenseRef-Google-Antigravity-Terms",),
        "evidence": "https://antigravity.google/terms and https://policies.google.com/terms",
        "note": "Google program under Google's terms; downloaded by the user's server, not distributed by REDIMO",
    },
    ("library", "Splendid Grand Piano samples"): {
        "version": "", "licenses": ("LicenseRef-PublicDomain-claimed",),
        "evidence": "https://raw.githubusercontent.com/sfzinstruments/SplendidGrandPiano/master/README.md (sha256 441e881e…): "
                    "\"Public Domain samples by AKAI\"; no LICENSE file upstream",
        "note": "public domain as declared upstream, not CC0",
    },
    ("application", "muse"): {
        "version": "1.4.25-R9361.1", "licenses": (NOASSERTION,),
        "note": "downloaded by the user's server; Meta terms apply",
    },
}
# One product of an installer under one name: the name of the installer script and the name of its download.
PRODUCT_NAMES = {"gemini": "gemini-cli", "groq": "groq-code-cli", "kimi": "kimi-code", "qwen": "qwen-code"}

SPDX_IDS = {
    "0BSD", "AGPL-1.0-only", "AGPL-1.0-or-later", "AGPL-3.0-only",
    "AGPL-3.0-or-later", "Apache-2.0", "Artistic-2.0", "BSD-2-Clause",
    "BSD-3-Clause", "BSL-1.0", "BlueOak-1.0.0", "CC-BY-4.0",
    "CC0-1.0", "EPL-1.0", "EPL-2.0", "GPL-1.0-only",
    "GPL-1.0-or-later", "GPL-2.0-only", "GPL-2.0-or-later",
    "GPL-3.0-only", "GPL-3.0-or-later", "ISC", "LGPL-2.0-only",
    "LGPL-2.0-or-later", "LGPL-2.1-only", "LGPL-2.1-or-later",
    "LGPL-3.0-only", "LGPL-3.0-or-later", "MIT", "MPL-2.0",
    "OFL-1.1", "PSF-2.0", "Python-2.0", "Unlicense", "Zlib",
}

INSTALLER_RE = re.compile(
    r"(?i)^(?:setup(?:[-_].*)?|install(?:[-_].*)?|instalovat|.*installer.*)"
    r"\.(?:sh|py|ps1)$"
)
SPDX_RE = re.compile(r"SPDX-License-Identifier\s*:\s*([^\r\n*]+)", re.I)
SUM_RE = re.compile(r"^([0-9a-fA-F]{64})[ \t]+[* ]?(.+)$")
REQ_RE = re.compile(
    r"^\s*([A-Za-z0-9_.-]+)(?:\[[^]]+\])?==([^\s;\\]+).*?"
    r"--hash=(sha256):([0-9a-fA-F]{64})\s*$",
    re.I,
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def safe_relpath(value: str) -> str:
    value = value.replace("\\", "/")
    path = PurePosixPath(value)
    if path.is_absolute() or not path.parts or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"nebezpečná cesta v SHA256SUMS: {value!r}")
    if any(ord(char) < 32 for char in value):
        raise ValueError("riadiaci znak v ceste v SHA256SUMS")
    return path.as_posix()


def locate_inventory(root: Path) -> tuple[Path, Path, str]:
    root = root.resolve()
    if not root.is_dir() or not (root / "foundation").is_dir():
        raise ValueError("argument musí byť adresár rozbaleného vydania s foundation/")
    candidates = ((root / "SHA256SUMS", "SHA256SUMS"),
                  (root / "foundation" / "SHA256SUMS", "foundation/SHA256SUMS"))
    for path, label in candidates:
        if path.is_file():
            return root, path, label
    raise ValueError("nenašiel sa SHA256SUMS ani foundation/SHA256SUMS")


def parse_inventory(path: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    text = path.read_text(encoding="utf-8-sig")
    for line_no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        match = SUM_RE.fullmatch(line)
        if not match:
            raise ValueError(f"neplatný riadok SHA256SUMS {line_no}")
        rel = safe_relpath(match.group(2))
        if rel in seen:
            raise ValueError(f"duplicitná cesta v SHA256SUMS: {rel}")
        seen.add(rel)
        entries.append((rel, match.group(1).lower()))
    if not entries:
        raise ValueError("SHA256SUMS je prázdny")
    return entries


def joined_inside(base: Path, rel: str) -> Path:
    path = (base / Path(*PurePosixPath(rel).parts)).resolve()
    try:
        path.relative_to(base.resolve())
    except ValueError as exc:
        raise ValueError(f"cesta opúšťa strom vydania: {rel}") from exc
    return path


def release_label(root: Path, path: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def header_license(path: Path) -> str:
    with path.open("rb") as handle:
        head = handle.read(32768).decode("utf-8", errors="ignore")
    match = SPDX_RE.search("\n".join(head.splitlines()[:80]))
    return match.group(1).strip().rstrip("*/ ") if match else NOASSERTION


def usage_for_path(rel: str) -> str:
    lower = rel.lower()
    name = PurePosixPath(lower).name
    parts = PurePosixPath(lower).parts
    if any(part in {"test", "tests", "testy", "qa"} for part in parts) or name.startswith("test-") or name.startswith("test_"):
        return "test"
    if name.startswith(("build-", "build_")) or "/build/" in f"/{lower}/":
        return "build"
    if (name.startswith(("readme", "license", "notice", "ofl-", "cc-")) or
            name.endswith((".md", ".rst"))):
        return "dokumentácia"
    return "runtime"


def normalize_license(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("type") or value.get("name") or value.get("url")
    if not isinstance(value, str) or not value.strip():
        return NOASSERTION
    value = value.strip()
    if value.upper() in {"UNLICENSED", "UNKNOWN", "NONE", "N/A"} or value.upper().startswith("SEE LICENSE IN "):
        return NOASSERTION
    aliases = {
        "Apache 2.0": "Apache-2.0", "Apache-2": "Apache-2.0",
        "BSD": "BSD-3-Clause", "Public Domain": "LicenseRef-PublicDomain-claimed",
        "SIL Open Font License 1.1": "OFL-1.1",
    }
    return aliases.get(value, value)


def licence_flag(licenses: Iterable[str]) -> str | None:
    values = [normalize_license(item) for item in licenses]
    if not values or all(item == NOASSERTION for item in values):
        return "none"
    if any(re.search(r"(?:^|[^A-Z])(?:A?GPL|LGPL)-", item.upper()) for item in values):
        return "copyleft"
    return None


def license_objects(values: Iterable[str]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    normalized = sorted({normalize_license(item) for item in values}, key=str.casefold)
    # A LicenseRef is a valid SPDX expression of its own (CycloneDX takes one expression, not one beside licences).
    if len(normalized) == 1 and re.fullmatch(r"LicenseRef-[A-Za-z0-9.-]+", normalized[0]):
        return [{"expression": normalized[0]}]
    for value in normalized:
        if value in SPDX_IDS:
            result.append({"license": {"id": value}})
        elif re.fullmatch(r"[A-Za-z0-9.+-]+(?:\s+(?:AND|OR|WITH)\s+[A-Za-z0-9.+-]+)+", value):
            result.append({"expression": value})
        else:
            result.append({"license": {"name": value}})
    return result


class ComponentStore:
    def __init__(self) -> None:
        self._items: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}

    def add(
        self,
        *,
        component_type: str,
        name: str,
        version: str | None = None,
        usage: str,
        licenses: Iterable[str] = (NOASSERTION,),
        source: str | None = None,
        hashes: Iterable[tuple[str, str]] = (),
        purl: str | None = None,
        properties: Iterable[tuple[str, str]] = (),
        fields: dict[str, Any] | None = None,
    ) -> None:
        name = str(name).strip()
        version = str(version).strip() if version is not None and str(version).strip() else ""
        purl = purl or ""
        if not name:
            return
        key = (component_type, name, version, usage, purl)
        item = self._items.get(key)
        if item is None:
            seed = "\0".join(key).encode("utf-8")
            item = {
                "type": component_type,
                "bom-ref": "urn:redimo:sbom:" + hashlib.sha256(seed).hexdigest()[:32],
                "name": name,
                "_licenses": set(),
                "_hashes": set(),
                "_properties": {("redimo:usage", usage)},
            }
            if version:
                item["version"] = version
            if purl:
                item["purl"] = purl
            # Further CycloneDX fields of the component as found (supplier, externalReferences).
            item.update(fields or {})
            self._items[key] = item
        new_licenses = {normalize_license(value) for value in licenses}
        if new_licenses - {NOASSERTION}:
            item["_licenses"].discard(NOASSERTION)
        if not item["_licenses"] or new_licenses != {NOASSERTION}:
            item["_licenses"].update(new_licenses)
        item["_hashes"].update((alg, digest.lower()) for alg, digest in hashes if digest)
        if source:
            item["_properties"].add(("redimo:source", source))
        item["_properties"].update((str(key), str(value)) for key, value in properties)

    def finalize(self) -> tuple[list[dict[str, Any]], Counter[str]]:
        output: list[dict[str, Any]] = []
        flags: Counter[str] = Counter()
        for raw in self._items.values():
            licenses = set(raw.pop("_licenses")) or {NOASSERTION}
            hashes = set(raw.pop("_hashes"))
            properties = set(raw.pop("_properties"))
            licenses = apply_verified(raw, licenses, properties)
            flag = licence_flag(licenses)
            if flag:
                flags[flag] += 1
                properties.add(("redimo:licence-flag", flag))
            raw["licenses"] = license_objects(licenses)
            if hashes:
                raw["hashes"] = [
                    {"alg": algorithm, "content": digest}
                    for algorithm, digest in sorted(hashes)
                ]
            raw["properties"] = [
                {"name": key, "value": value}
                for key, value in sorted(properties, key=lambda pair: (pair[0], pair[1]))
            ]
            output.append(raw)
        output.sort(key=lambda item: (
            item["type"], item["name"].casefold(), item.get("version", ""), item["bom-ref"]
        ))
        return output, flags


def apply_verified(raw: dict[str, Any], licenses: set[str], properties: set[tuple[str, str]]) -> set[str]:
    """The licence read from the primary source for exactly this version (VERIFIED_LICENCES), with its evidence."""
    known = VERIFIED_LICENCES.get((raw["type"], raw["name"]))
    if not known:
        return licenses
    if raw.get("version", "") != known["version"]:
        properties.add(("redimo:licence-verified-version", known["version"] or "(bez verzie)"))
        return licenses
    if known.get("purl") and not raw.get("purl"):
        raw["purl"] = known["purl"]
    properties.add(("redimo:licence-review", LICENCE_REVIEW))
    if known.get("evidence"):
        properties.add(("redimo:licence-evidence", known["evidence"]))
    if known.get("note"):
        properties.add(("redimo:licence-note", known["note"]))
    ancestor = known.get("ancestor")
    if ancestor:
        raw["pedigree"] = {"ancestors": [{
            "type": ancestor["type"], "name": ancestor["name"], "licenses": license_objects(ancestor["licenses"]),
            "properties": [{"name": "redimo:licence-evidence", "value": ancestor["evidence"]}],
        }]}
    return set(known["licenses"])


def line_of(text: str, needle: str) -> int:
    offset = text.find(needle)
    return text.count("\n", 0, offset) + 1 if offset >= 0 else 1


def npm_integrity_hash(value: Any) -> list[tuple[str, str]]:
    if not isinstance(value, str) or "-" not in value:
        return []
    algorithm, encoded = value.split("-", 1)
    if algorithm.lower() not in {"sha256", "sha384", "sha512"}:
        return []
    try:
        digest = base64.b64decode(encoded + "===", validate=False).hex()
    except (ValueError, TypeError):
        return []
    return [(algorithm.upper().replace("SHA", "SHA-"), digest)]


def artifact_name_version(filename: str) -> tuple[str, str | None, str]:
    if filename.endswith(".whl"):
        parts = filename[:-4].split("-")
        for index in range(1, len(parts)):
            if parts[index] and parts[index][0].isdigit():
                return parts[index - 1].replace("_", "-"), parts[index], "pypi"
    if filename.endswith(".deb") and "_" in filename:
        parts = filename[:-4].split("_")
        if len(parts) >= 2:
            return parts[0], parts[1], "deb"
    return filename, None, "generic"


def purl_for(ecosystem: str, name: str, version: str | None) -> str | None:
    if not version:
        return None
    if ecosystem == "npm":
        return f"pkg:npm/{quote(name, safe='/')}@{quote(version, safe='.+-')}"
    if ecosystem == "pypi":
        normalized = re.sub(r"[-_.]+", "-", name).lower()
        return f"pkg:pypi/{quote(normalized)}@{quote(version, safe='.+-')}"
    if ecosystem == "deb":
        return f"pkg:deb/ubuntu/{quote(name)}@{quote(version, safe='.+:~-')}"
    return None


def companion_product_license(base: Path) -> str:
    for name in ("LICENSE", "NOTICE"):
        path = base / name
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")[:50000].upper()
        if "GNU AFFERO GENERAL PUBLIC LICENSE" in text or "AGPL-3.0-ONLY" in text:
            return "AGPL-3.0-only"
        if "GNU LESSER GENERAL PUBLIC LICENSE" in text:
            return "LGPL-3.0-only"
        if "GNU GENERAL PUBLIC LICENSE" in text:
            return "GPL-3.0-only"
    return NOASSERTION


def collect_json_locks(
    store: ComponentStore,
    inventory_base: Path,
    root: Path,
    entries: list[tuple[str, str]],
) -> tuple[
    list[tuple[str, str, str, str, list[tuple[str, str]]]],
    dict[str, list[tuple[str, str, str, str, str, list[tuple[str, str]], str | None, str]]],
]:
    npm_records: list[tuple[str, str, str, str, list[tuple[str, str]]]] = []
    lock_records: dict[str, list[tuple[str, str, str, str, str, list[tuple[str, str]], str | None, str]]] = {}
    for rel, _ in entries:
        lower = PurePosixPath(rel).name.lower()
        if not lower.endswith(".json") or not ("lock" in lower or "package" in lower):
            continue
        path = joined_inside(inventory_base, rel)
        try:
            text = path.read_text(encoding="utf-8")
            data = json.loads(text)
        except (UnicodeError, json.JSONDecodeError):
            continue
        source_path = release_label(root, path)
        if isinstance(data, dict) and isinstance(data.get("packages"), dict):
            for package_path, package in data["packages"].items():
                if not package_path or "node_modules/" not in package_path or not isinstance(package, dict):
                    continue
                tail = package_path.rsplit("node_modules/", 1)[-1]
                parts = tail.split("/")
                name = "/".join(parts[:2]) if parts[0].startswith("@") and len(parts) > 1 else parts[0]
                version = package.get("version")
                if not isinstance(version, str) or not version:
                    continue
                usage = "build" if package.get("dev") else "runtime"
                license_value = normalize_license(package.get("license"))
                source = f"{source_path}:{line_of(text, json.dumps(package_path))}"
                hashes = npm_integrity_hash(package.get("integrity"))
                store.add(
                    component_type="library", name=name, version=version, usage=usage,
                    licenses=(license_value,), source=source, hashes=hashes,
                    purl=purl_for("npm", name, version),
                    properties=(("redimo:origin", "bundled-lock"), ("redimo:package-manager", "npm")),
                )
                npm_records.append((name, version, usage, license_value, hashes))
                lock_records.setdefault(PurePosixPath(rel).name, []).append(
                    ("library", name, version, usage, license_value, hashes,
                     purl_for("npm", name, version), "npm")
                )
            continue
        if isinstance(data, dict) and data.get("library") and data.get("version"):
            name = str(data["library"])
            version = str(data["version"])
            source = f"{source_path}:{line_of(text, '\"library\"')}"
            store.add(
                component_type="library", name=name, version=version, usage="runtime",
                licenses=(companion_product_license(inventory_base),), source=source,
                properties=(("redimo:origin", "bundled-lock"),),
            )
            lock_records.setdefault(PurePosixPath(rel).name, []).append(
                ("library", name, version, "runtime", companion_product_license(inventory_base),
                 [], None, "direct")
            )
            continue
        if isinstance(data, dict) and (isinstance(data.get("wheels"), list) or isinstance(data.get("artifacts"), list)):
            artifacts = data.get("wheels") or data.get("artifacts") or []
            for artifact in artifacts:
                if not isinstance(artifact, dict) or not isinstance(artifact.get("name"), str):
                    continue
                filename = artifact["name"]
                name, version, ecosystem = artifact_name_version(filename)
                if filename == "source.zip" and data.get("commit"):
                    name, version, ecosystem = "groq-mcp-server", str(data["commit"]), "generic"
                hashes = []
                if re.fullmatch(r"[0-9a-fA-F]{64}", str(artifact.get("sha256", ""))):
                    hashes.append(("SHA-256", str(artifact["sha256"])))
                source = f"{source_path}:{line_of(text, json.dumps(filename))}"
                store.add(
                    component_type="library", name=name, version=version, usage="runtime",
                    licenses=(NOASSERTION,), source=source, hashes=hashes,
                    purl=purl_for(ecosystem, name, version),
                    properties=(("redimo:origin", "bundled-lock"),
                                ("redimo:package-manager", ecosystem)),
                )
                lock_records.setdefault(PurePosixPath(rel).name, []).append(
                    ("library", name, version or "", "runtime", NOASSERTION, hashes,
                     purl_for(ecosystem, name, version), ecosystem)
                )
            continue
        if isinstance(data, dict) and data.get("product") and data.get("version"):
            hashes: list[tuple[str, str]] = []
            for field, algorithm, length in (("elf_sha256", "SHA-256", 64), ("archive_sha512", "SHA-512", 128)):
                value = str(data.get(field, ""))
                if re.fullmatch(f"[0-9a-fA-F]{{{length}}}", value):
                    hashes.append((algorithm, value))
            store.add(
                component_type="application", name=str(data["product"]), version=str(data["version"]),
                usage="runtime", licenses=(NOASSERTION,),
                source=f"{source_path}:{line_of(text, '\"product\"')}", hashes=hashes,
                properties=(("redimo:origin", "bundled-lock"),),
            )
            lock_records.setdefault(PurePosixPath(rel).name, []).append(
                ("application", str(data["product"]), str(data["version"]), "runtime",
                 NOASSERTION, hashes, None, "direct")
            )
    return npm_records, lock_records


def collect_text_locks(
    store: ComponentStore,
    inventory_base: Path,
    root: Path,
    entries: list[tuple[str, str]],
) -> dict[str, list[tuple[str, str, str, list[tuple[str, str]]]]]:
    result: dict[str, list[tuple[str, str, str, list[tuple[str, str]]]]] = {}
    for rel, _ in entries:
        basename = PurePosixPath(rel).name
        lower = basename.lower()
        if lower.endswith(".json") or not ("lock" in lower or "requirements" in lower):
            continue
        path = joined_inside(inventory_base, rel)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeError:
            continue
        records: list[tuple[str, str, str, list[tuple[str, str]]]] = []
        source_path = release_label(root, path)
        for line_no, line in enumerate(lines, 1):
            match = REQ_RE.match(line)
            if not match:
                continue
            name, version, algorithm, digest = match.groups()
            hashes = [(algorithm.upper().replace("SHA", "SHA-"), digest)]
            source = f"{source_path}:{line_no}"
            store.add(
                component_type="library", name=name, version=version, usage="runtime",
                licenses=(NOASSERTION,), source=source, hashes=hashes,
                purl=purl_for("pypi", name, version),
                properties=(("redimo:origin", "bundled-lock"), ("redimo:package-manager", "pip")),
            )
            records.append((name, version, source, hashes))
        if records:
            result[basename] = records
    return result


def shell_logical_lines(text: str) -> list[tuple[int, str]]:
    result: list[tuple[int, str]] = []
    buffer = ""
    start = 1
    for line_no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not buffer:
            start = line_no
        if stripped.endswith("\\"):
            buffer += stripped[:-1] + " "
            continue
        buffer += stripped
        if buffer:
            result.append((start, buffer))
        buffer = ""
    if buffer:
        result.append((start, buffer))
    return result


def split_shell_words(value: str) -> list[str]:
    try:
        return shlex.split(value, comments=True, posix=True)
    except ValueError:
        return value.replace("(", " ").replace(")", " ").split()


def shell_facts(text: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    scalars: dict[str, str] = {}
    arrays: dict[str, list[str]] = {}
    for _, line in shell_logical_lines(text):
        array_matches = list(re.finditer(
            r"([A-Za-z_][A-Za-z0-9_]*)\s*(\+?=)\s*\(([^)]*)\)", line
        ))
        if array_matches:
            for array in array_matches:
                name, operation, body = array.groups()
                values = [word for word in split_shell_words(body) if not word.startswith("$")]
                if operation == "+=":
                    arrays.setdefault(name, []).extend(values)
                else:
                    arrays[name] = values
            continue
        scalar = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.+?)\s*(?:#.*)?$", line)
        if scalar and "$" not in scalar.group(2) and "$(" not in scalar.group(2):
            value = scalar.group(2).strip().strip("\"'")
            if value and not any(char.isspace() for char in value):
                scalars[scalar.group(1)] = value
    return scalars, arrays


def expand_scalars(value: str, scalars: dict[str, str]) -> str:
    for _ in range(4):
        previous = value
        value = re.sub(
            r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)",
            lambda match: scalars.get(match.group(1) or match.group(2), match.group(0)),
            value,
        )
        if value == previous:
            break
    return value


def usage_for_package(name: str) -> str:
    lower = name.lower()
    build = {"binutils", "build-essential", "gcc", "g++", "make", "cmake", "pkg-config", "setuptools", "wheel"}
    if lower in build or lower.endswith(("-dev", "-devel")):
        return "build"
    if lower.startswith(("pytest", "coverage", "tox", "jest", "vitest", "playwright")):
        return "test"
    return "runtime"


def installer_product_name(script_name: str, text: str, variable: str) -> str:
    if variable == "node_version":
        return "node"
    if variable == "python_version":
        return "python"
    stem = Path(script_name).stem.lower()
    name = re.sub(r"^(?:install[-_]?|setup[-_]?)", "", stem) or stem
    if name == "vault" and "openbao" in text.lower():
        return "openbao"
    name = name.replace("_", "-")
    return PRODUCT_NAMES.get(name, name)


def adapter_pin_scalars(text: str, inventory_base: Path) -> dict[str, str]:
    """An installer that reads its pin from its adapter (pin=$(python3 "$adapter" --pin); read -r version ... <<< "$pin")
    gets the adapter's VERSION constant as that variable, so its download URL names the real version."""
    adapter = re.search(r'adapter=.*?/([A-Za-z0-9_]+\.py)"', text)
    read = re.search(r'read\s+-r\s+([A-Za-z_][A-Za-z0-9_]*)[^\n<]*<<<\s*"\$pin"', text)
    if not adapter or not read or "--pin" not in text:
        return {}
    path = inventory_base / adapter.group(1)
    if not path.is_file():
        return {}
    match = re.search(r'^VERSION\s*=\s*"([0-9][A-Za-z0-9.+-]*)"', path.read_text(encoding="utf-8", errors="ignore"), re.M)
    return {read.group(1): match.group(1)} if match else {}


def url_product(url: str) -> tuple[str, str | None] | None:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    host = parsed.hostname or ""
    parts = [part for part in parsed.path.split("/") if part]
    if host in {"pypi.org", "archive.ubuntu.com", "security.ubuntu.com", "openbao.org"}:
        return None
    if host == "registry.npmjs.org" and len(parts) >= 3 and parts[-2] == "-":
        filename = parts[-1]
        match = re.match(r"(.+)-([0-9][A-Za-z0-9.+-]*)\.tgz$", filename)
        return (match.group(1), match.group(2)) if match else None
    if host == "nodejs.org":
        version = next((part[1:] for part in parts if re.fullmatch(r"v[0-9][A-Za-z0-9.+-]*", part)), None)
        return "node", version
    if host == "github.com" and "releases" in parts and "download" in parts:
        try:
            index = parts.index("download")
            name = parts[1]
            version = re.sub(r"^(?:rust-)?v", "", parts[index + 1])
            return name, version
        except (ValueError, IndexError):
            return None
    if host == "huggingface.co" and len(parts) >= 4 and "resolve" in parts:
        index = parts.index("resolve")
        return "/".join(parts[:2]), parts[index + 1] if len(parts) > index + 1 else None
    if host == "code.kimi.com" and len(parts) >= 3:
        return "kimi-code", parts[2]
    if host == "x.ai" and parts:
        match = re.search(r"grok-([0-9][A-Za-z0-9.+-]*)-linux", parts[-1])
        return ("grok", match.group(1)) if match else None
    if host == "storage.googleapis.com" and "antigravity-cli" in parts:
        version = next((part.split("-", 1)[0] for part in parts if re.match(r"[0-9]+\.[0-9]+", part)), None)
        return "Google Antigravity CLI", version
    return None


def collect_installers(
    store: ComponentStore,
    inventory_base: Path,
    root: Path,
    entries: list[tuple[str, str]],
    lock_packages: dict[str, list[tuple[str, str, str, list[tuple[str, str]]]]],
    npm_records: list[tuple[str, str, str, str, list[tuple[str, str]]]],
    json_lock_records: dict[str, list[tuple[str, str, str, str, str, list[tuple[str, str]], str | None, str]]],
) -> None:
    for rel, _ in entries:
        basename = PurePosixPath(rel).name
        if not INSTALLER_RE.match(basename):
            continue
        path = joined_inside(inventory_base, rel)
        try:
            text = path.read_text(encoding="utf-8", errors="strict")
        except UnicodeError:
            continue
        source_path = release_label(root, path)
        scalars, arrays = shell_facts(text)
        for variable, value in adapter_pin_scalars(text, inventory_base).items():
            scalars.setdefault(variable, value)
        script_key = re.sub(r"^install[-_]?", "", Path(basename).stem.lower()).replace("_", "-")
        for lock_name, records in json_lock_records.items():
            lock_key = Path(lock_name).stem.lower().replace("_", "-").removesuffix(".lock")
            lock_product = lock_key.removesuffix("-lock")
            for suffix in ("-package", "-sdk", "-requirements", "-runtime"):
                if lock_product.endswith(suffix):
                    lock_product = lock_product[:-len(suffix)]
                    break
            linked = lock_name in text or (script_key and script_key == lock_product)
            if not linked:
                continue
            if lock_name in text:
                evidence_needle = lock_name
            else:
                wrapper = "install_" + script_key.replace("-", "_") + ".py"
                evidence_needle = next(
                    (needle for needle in (wrapper, ".LOCK", "lock=json", "lock =") if needle in text),
                    "",
                )
                if not evidence_needle:
                    continue
            source = f"{source_path}:{line_of(text, evidence_needle)}"
            for component_type, name, version, usage, license_value, hashes, purl, manager in records:
                store.add(
                    component_type=component_type, name=name, version=version or None, usage=usage,
                    licenses=(license_value,), source=source, hashes=hashes, purl=purl,
                    properties=(("redimo:origin", "installer"), ("redimo:package-manager", manager)),
                )
        for lock_name, records in lock_packages.items():
            if lock_name not in text:
                continue
            source = f"{source_path}:{line_of(text, lock_name)}"
            for name, version, _, hashes in records:
                store.add(
                    component_type="library", name=name, version=version, usage="runtime",
                    licenses=(NOASSERTION,), source=source, hashes=hashes,
                    purl=purl_for("pypi", name, version),
                    properties=(("redimo:origin", "installer"), ("redimo:package-manager", "pip")),
                )
        for variable, value in sorted(scalars.items()):
            if not variable.lower().endswith("version") or not re.fullmatch(r"v?[0-9][A-Za-z0-9.+-]*", value):
                continue
            name = installer_product_name(basename, text, variable.lower())
            line_no = line_of(text, f"{variable}=")
            store.add(
                component_type="application", name=name, version=value.lstrip("v"), usage="runtime",
                licenses=(NOASSERTION,), source=f"{source_path}:{line_no}",
                properties=(("redimo:origin", "installer"), ("redimo:package-manager", "direct")),
            )
        for line_no, logical in shell_logical_lines(text):
            expanded = expand_scalars(logical, scalars)
            for url in re.findall(r"https://[^\s\"'\\)]+", expanded):
                product = url_product(url.rstrip(";,"))
                if product:
                    name, version = product
                    extra: tuple[tuple[str, str], ...] = ()
                    # A version the generator cannot resolve offline is not written as if it were one.
                    if version and "$" in version:
                        extra, version = (("redimo:version-unresolved", version),), None
                    store.add(
                        component_type="library" if "huggingface.co" in url else "application",
                        name=name, version=version, usage="runtime",
                        licenses=(NOASSERTION,), source=f"{source_path}:{line_no}",
                        properties=(("redimo:origin", "installer"), ("redimo:package-manager", "direct")) + extra,
                    )
            if re.search(r"\bapt(?:-get)?\b", logical) and re.search(r"\binstall\b", logical):
                try:
                    tokens = shlex.split(logical, comments=True, posix=True)
                except ValueError:
                    tokens = logical.split()
                try:
                    install_index = tokens.index("install")
                except ValueError:
                    continue
                package_tokens: list[str] = []
                for token in tokens[install_index + 1:]:
                    variable = re.fullmatch(r"\"?\$\{([A-Za-z_][A-Za-z0-9_]*)\[@\]\}\"?", token)
                    if variable:
                        values = arrays.get(variable.group(1), [])
                        if not values and variable.group(1) == "missing":
                            values = arrays.get("packages", [])
                        package_tokens.extend(values)
                    elif not token.startswith("-"):
                        package_tokens.append(token)
                for token in package_tokens:
                    token = token.strip("\"'")
                    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+.-]*(?::[A-Za-z0-9_-]+)?(?:=[^\s]+)?", token):
                        continue
                    name, separator, version = token.partition("=")
                    store.add(
                        component_type="library", name=name, version=version if separator else None,
                        usage=usage_for_package(name), licenses=(NOASSERTION,),
                        source=f"{source_path}:{line_no}",
                        purl=purl_for("deb", name, version if separator else None),
                        properties=(("redimo:origin", "installer"), ("redimo:package-manager", "apt")),
                    )
            if re.search(r"\b(?:pip|python[^ ]*\s+-I?m\s+pip)\b", logical) and re.search(r"\b(?:install|download)\b", logical):
                for lock_name, records in lock_packages.items():
                    if lock_name not in logical:
                        continue
                    for name, version, _, hashes in records:
                        store.add(
                            component_type="library", name=name, version=version, usage="runtime",
                            licenses=(NOASSERTION,), source=f"{source_path}:{line_no}", hashes=hashes,
                            purl=purl_for("pypi", name, version),
                            properties=(("redimo:origin", "installer"), ("redimo:package-manager", "pip")),
                        )
                for name, version in re.findall(r"\b([A-Za-z0-9_.-]+)==([^\s\"']+)", logical):
                    store.add(
                        component_type="library", name=name, version=version, usage="runtime",
                        licenses=(NOASSERTION,), source=f"{source_path}:{line_no}",
                        purl=purl_for("pypi", name, version),
                        properties=(("redimo:origin", "installer"), ("redimo:package-manager", "pip")),
                    )
            if re.search(r"\bnpm(?:-cli\.js)?\s+ci\b", logical) and "deepseek-package-lock.json" in text:
                for name, version, usage, license_value, hashes in npm_records:
                    store.add(
                        component_type="library", name=name, version=version, usage=usage,
                        licenses=(license_value,), source=f"{source_path}:{line_no}", hashes=hashes,
                        purl=purl_for("npm", name, version),
                        properties=(("redimo:origin", "installer"), ("redimo:package-manager", "npm")),
                    )


VCSL_PIANO_RE = re.compile(
    r"The piano bank uses recordings from the Versilian Community Sample Library \(VCSL\) by Versilian Studios LLC\."
    r"[^\n]*?Source: (https://github\.com/sgossner/VCSL/tree/([0-9a-f]{40}))"
)


def collect_notice_components(store: ComponentStore, inventory_base: Path, root: Path, entries: list[tuple[str, str]]) -> None:
    names = {PurePosixPath(rel).name for rel, _ in entries}
    notice = inventory_base / "THEME-NOTICES.txt"
    if "OFL-InstrumentSans.txt" in names and notice.is_file():
        store.add(
            component_type="library", name="Instrument Sans", usage="runtime",
            licenses=("OFL-1.1",), source=f"{release_label(root, notice)}:7",
            properties=(("redimo:origin", "bundled-notice"),),
        )
    if notice.is_file():
        text = notice.read_text(encoding="utf-8", errors="ignore")
        if "Versilian Community Sample Library" in text:
            store.add(
                component_type="library", name="Versilian Community Sample Library", usage="runtime",
                licenses=("CC0-1.0",),
                source=f"{release_label(root, notice)}:{line_of(text, 'Versilian Community Sample Library')}",
                properties=(("redimo:origin", "bundled-notice"),),
            )
        vcsl_piano = VCSL_PIANO_RE.search(text)
        if vcsl_piano:
            url, commit = vcsl_piano.group(1), vcsl_piano.group(2)
            store.add(
                component_type="library", name="VCSL Grand Piano, Steinway B", version=commit, usage="runtime",
                licenses=("CC0-1.0",),
                source=f"{release_label(root, notice)}:{line_of(text, 'The piano bank uses recordings from the Versilian')}",
                properties=(("redimo:origin", "bundled-notice"), ("redimo:vcsl-folder", "Grand Piano, Steinway B"),
                            ("redimo:licence-evidence", url + " (CC0-1.0, CC0-VCSL.txt)"),
                            ("redimo:licence-note", "recordings trimmed, retuned, normalized and converted to mono MP3")),
                fields={"supplier": {"name": "Versilian Studios LLC"},
                        "externalReferences": [{"type": "vcs", "url": url}]},
            )
        # Releases before 2001518 named the earlier piano bank; it is listed only where the notice still names it.
        if "Splendid Grand Piano" in text:
            store.add(
                component_type="library", name="Splendid Grand Piano samples", usage="runtime",
                licenses=(NOASSERTION,),
                source=f"{release_label(root, notice)}:{line_of(text, 'Splendid Grand Piano')}",
                properties=(("redimo:origin", "bundled-notice"),),
            )


MUSE_URL_RE = re.compile(r"https://lookaside\.facebook\.com/lookaside/muse/download/")


def collect_adapter_downloads(store: ComponentStore, inventory_base: Path, root: Path, entries: list[tuple[str, str]]) -> None:
    """A native client an adapter downloads itself (Meta muse in meta_native.py): its pinned version, size and hash."""
    for rel, _ in entries:
        if not rel.endswith(".py"):
            continue
        path = joined_inside(inventory_base, rel)
        text = path.read_text(encoding="utf-8", errors="ignore")
        if not MUSE_URL_RE.search(text):
            continue
        version = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
        digest = re.search(r'^SHA256\s*=\s*"([0-9a-fA-F]{64})"', text, re.M)
        size = re.search(r"^SIZE\s*=\s*([0-9]+)", text, re.M)
        if not version:
            continue
        url = ("https://lookaside.facebook.com/lookaside/muse/download/"
               f"?channel=muse&version={version.group(1)}&file=muse-x86-linux")
        properties = [("redimo:origin", "adapter-download"), ("redimo:package-manager", "direct"),
                      ("redimo:download-url", url), ("redimo:vendor", "Meta")]
        if size:
            properties.append(("redimo:size-bytes", size.group(1)))
        store.add(
            component_type="application", name="muse", version=version.group(1), usage="runtime",
            licenses=(NOASSERTION,), source=f"{release_label(root, path)}:{line_of(text, 'lookaside.facebook.com')}",
            hashes=(("SHA-256", digest.group(1)),) if digest else (), properties=properties,
        )


def collect_test_containers(store: ComponentStore, inventory_base: Path, root: Path, entries: list[tuple[str, str]]) -> None:
    for rel, _ in entries:
        lower = rel.lower()
        if not lower.endswith((".sh", ".py", ".ps1")) or "test" not in lower:
            continue
        path = joined_inside(inventory_base, rel)
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_no, line in enumerate(text.splitlines(), 1):
            match = re.search(r"\b(?:docker|podman)\s+(?:pull|run)\s+(?:--?[A-Za-z0-9_.-]+(?:=[^\s]+)?\s+)*([A-Za-z0-9][A-Za-z0-9._/-]*(?::[A-Za-z0-9._-]+|@sha256:[0-9a-fA-F]{64})?)", line)
            if not match or "$" in match.group(1):
                continue
            image = match.group(1)
            name, version = image, None
            if "@sha256:" in image:
                name, version = image.split("@", 1)
            elif ":" in image.rsplit("/", 1)[-1]:
                name, version = image.rsplit(":", 1)
            store.add(
                component_type="container", name=name, version=version, usage="test",
                licenses=(NOASSERTION,), source=f"{release_label(root, path)}:{line_no}",
                properties=(("redimo:container-scope", "len skúšky"), ("redimo:origin", "test-script")),
            )


def build_bom(root_arg: Path, commit: str | None, verify_files: bool = True) -> tuple[dict[str, Any], Counter[str]]:
    root, inventory_path, inventory_label = locate_inventory(root_arg)
    inventory_base = inventory_path.parent
    entries = parse_inventory(inventory_path)
    store = ComponentStore()

    for rel, expected_hash in entries:
        path = joined_inside(inventory_base, rel)
        if not path.is_file():
            raise ValueError(f"chýba súbor uvedený v SHA256SUMS: {rel}")
        if verify_files:
            actual_hash = sha256_file(path)
            if actual_hash != expected_hash:
                raise ValueError(f"nesedí SHA-256 súboru: {rel}")
        store.add(
            component_type="file", name=rel, usage=usage_for_path(rel),
            licenses=(header_license(path),), hashes=(("SHA-256", expected_hash),),
            source=inventory_label,
            properties=(("redimo:origin", "release-inventory"),),
        )

    npm_records, json_lock_records = collect_json_locks(store, inventory_base, root, entries)
    lock_packages = collect_text_locks(store, inventory_base, root, entries)
    collect_installers(
        store, inventory_base, root, entries, lock_packages, npm_records, json_lock_records
    )
    collect_notice_components(store, inventory_base, root, entries)
    collect_adapter_downloads(store, inventory_base, root, entries)
    collect_test_containers(store, inventory_base, root, entries)
    components, flags = store.finalize()

    properties = [
        {"name": "redimo:inventory-source-path", "value": inventory_label},
        {"name": "redimo:inventory-source-sha256", "value": sha256_file(inventory_path)},
        {"name": "redimo:inventory-files-verified", "value": "true" if verify_files else "false"},
        {"name": "redimo:network-access", "value": "none"},
    ]
    if commit:
        properties.append({"name": "redimo:git-commit", "value": commit})
    properties.sort(key=lambda item: item["name"])
    bom = {
        "$schema": "https://cyclonedx.org/schema/bom-1.5.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": generated_at().isoformat(timespec="seconds").replace("+00:00", "Z"),
            "tools": [{"vendor": "REDIMO", "name": TOOL_NAME, "version": TOOL_VERSION}],
            "properties": properties,
        },
        "components": components,
    }
    return bom, flags


def generated_at() -> datetime:
    """UTC time of the document: SOURCE_DATE_EPOCH (reproducible builds) when it is set, else now."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "")
    if epoch.isdigit():
        return datetime.fromtimestamp(int(epoch), timezone.utc)
    return datetime.now(timezone.utc)


def write_json(document: dict[str, Any], output: str) -> None:
    content = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if output == "-":
        sys.stdout.write(content)
        return
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", delete=False,
                                     dir=destination.parent, prefix=destination.name + ".", suffix=".tmp") as handle:
        handle.write(content)
        temporary = Path(handle.name)
    os.replace(temporary, destination)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Vytvorí offline CycloneDX 1.5 JSON z rozbaleného vydania REDIMO Nexus."
    )
    parser.add_argument("release_tree", type=Path, help="adresár s foundation/ a SHA256SUMS")
    parser.add_argument("--commit", help="git commit vydania (7 až 64 hexadecimálnych znakov)")
    parser.add_argument("-o", "--output", default="-", help="výstupný súbor; predvolene stdout")
    parser.add_argument("--no-verify-files", action="store_true",
                        help="neprepočítavať hashe súborov (v metadátach sa označí false)")
    args = parser.parse_args(argv)
    if args.commit and not re.fullmatch(r"[0-9a-fA-F]{7,64}", args.commit):
        parser.error("--commit musí mať 7 až 64 hexadecimálnych znakov")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        bom, flags = build_bom(args.release_tree, args.commit, not args.no_verify_files)
        write_json(bom, args.output)
    except (OSError, ValueError) as exc:
        print(f"CHYBA: {exc}", file=sys.stderr)
        return 2
    print(
        "Súhrn licencií: "
        f"copyleft={flags.get('copyleft', 0)}, bez licencie/NOASSERTION={flags.get('none', 0)}, "
        f"komponenty spolu={len(bom['components'])}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
