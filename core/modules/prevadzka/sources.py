# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Validate source mappings and prepare read-only statements with fixed projections."""
import re

from .shapes import FIELDS, SOURCE_FIELDS

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
# Relation contracts require metadata-only views. Also reject apparent value/content columns
# in protected projections, even when these have been assigned an allowed logical alias.
NON_METADATA = re.compile(r"value|payload|password|passwd|plaintext|ciphertext|credential|privatekey|keymaterial|"
                          r"secretdata|secrettext|secrethash|tokenbody|content|body|message|json|blob|bytes", re.I)


def _valid_identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def _valid_relation(value):
    if not isinstance(value, str):
        return False
    parts = value.split(".")
    return len(parts) <= 2 and all(map(_valid_identifier, parts))


def _value_column(value):
    collapsed = value.replace("_", "").casefold()
    return collapsed in {"secret", "token", "apikey", "raw", "material", "key"} or NON_METADATA.search(collapsed)


def validate_config(config):
    """The loader refuses unknown keys, unsafe identifiers and non-metadata columns."""
    if not isinstance(config, dict):
        return ["the section must be an object"]
    problems = []
    if config.keys() - {"mode", "sources"}:
        problems.append("only mode and sources are supported")
    mode = config.get("mode", "live")
    if mode not in ("live", "synthetic"):
        problems.append("mode must be live or synthetic")
    sources = config.get("sources", {})
    if not isinstance(sources, dict):
        return problems + ["sources must be an object"]
    if mode == "synthetic" and sources:
        problems.append("synthetic mode has no source mappings")
    if sources.keys() - SOURCE_FIELDS.keys():
        problems.append("sources has an unknown feed")
    for feed in SOURCE_FIELDS:
        if feed not in sources:
            continue
        settings = sources[feed]
        where = "sources." + feed
        if not isinstance(settings, dict) or settings.keys() != {"relation", "columns", "interval_s"}:
            problems.append(where + " must contain relation, columns and interval_s")
            continue
        if not _valid_relation(settings["relation"]):
            problems.append(where + ".relation must be a SQL identifier, optionally qualified by a schema")
        interval = settings["interval_s"]
        if type(interval) is not int or interval < 1:
            problems.append(where + ".interval_s must be a positive integer")
        columns = settings["columns"]
        if not isinstance(columns, dict) or columns.keys() != set(SOURCE_FIELDS[feed]):
            problems.append(where + ".columns must map exactly the logical fields: " + ", ".join(SOURCE_FIELDS[feed]))
            continue
        physical = tuple(columns.values())
        if not all(map(_valid_identifier, physical)):
            problems.append(where + ".columns must map to unqualified SQL identifiers")
        elif len({name.casefold() for name in physical}) != len(physical):
            problems.append(where + ".columns must map to distinct identifiers")
        elif feed in ("vault", "gates") and any(map(_value_column, physical)):
            problems.append(where + ".columns may refer only to metadata")
    return problems


def _quote(identifier):
    return "`%s`" % identifier


def compile_sources(config):
    """Return statements and freshness intervals from mappings verified by the loader."""
    compiled = {}
    for feed, settings in config.get("sources", {}).items():
        projection = ", ".join("%s AS %s" % (_quote(settings["columns"][field]), _quote(field))
                               for field in SOURCE_FIELDS[feed])
        relation = ".".join(map(_quote, settings["relation"].split(".")))
        order = _quote(FIELDS[feed][0])
        sql = "SELECT %s FROM %s ORDER BY %s" % (projection, relation, order)
        compiled[feed] = (sql, settings["interval_s"])
    return compiled
