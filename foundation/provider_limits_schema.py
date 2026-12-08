# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Validate the public v3 limits contract using the installed schema and stdlib."""
from datetime import date, datetime
from functools import lru_cache
import json
import math
from pathlib import Path
import re


_TYPES = {
    "object": lambda value: type(value) is dict,
    "array": lambda value: type(value) is list,
    "string": lambda value: type(value) is str,
    "boolean": lambda value: type(value) is bool,
    "integer": lambda value: type(value) is int,
    "number": lambda value: type(value) is int or (type(value) is float and math.isfinite(value)),
}
_KEYWORDS = {
    "$schema", "$defs", "$ref", "title", "type", "const", "enum", "required",
    "properties", "additionalProperties", "minProperties", "dependentRequired",
    "items", "minItems", "uniqueItems", "minLength", "maxLength", "pattern",
    "format", "minimum", "maximum", "oneOf", "anyOf", "allOf", "if", "then", "not",
}


@lru_cache(maxsize=1)
def _schema():
    return json.loads(Path(__file__).with_name("provider-limits-v3.schema.json").read_bytes())


def _matches(rule, value, definitions):
    # This interpreter covers the keywords used by the bundled contract.
    # Refuse unknown constraints if a future contract adds new keywords.
    if rule.keys() - _KEYWORDS:
        raise ValueError("Unsupported provider limits schema keyword")
    if "$ref" in rule:
        name = rule["$ref"].removeprefix("#/$defs/")
        if not _matches(definitions[name], value, definitions):
            return False
    if "type" in rule and not _TYPES[rule["type"]](value):
        return False
    if ("const" in rule and value != rule["const"]) or ("enum" in rule and value not in rule["enum"]):
        return False
    if isinstance(value, dict):
        fields = rule.get("properties", {})
        if (len(value) < rule.get("minProperties", 0) or set(rule.get("required", ())) - value.keys()
                or (rule.get("additionalProperties") is False and value.keys() - fields.keys())):
            return False
        if any(key in value and set(required) - value.keys()
               for key, required in rule.get("dependentRequired", {}).items()):
            return False
        if any(not _matches(fields[key], value[key], definitions) for key in fields.keys() & value.keys()):
            return False
    elif isinstance(value, list):
        if len(value) < rule.get("minItems", 0):
            return False
        if rule.get("uniqueItems") and any(item in value[:index] for index, item in enumerate(value)):
            return False
        if "items" in rule and not all(_matches(rule["items"], item, definitions) for item in value):
            return False
    elif isinstance(value, str):
        if not rule.get("minLength", 0) <= len(value) <= rule.get("maxLength", len(value)):
            return False
        if "pattern" in rule and not re.search(rule["pattern"], value):
            return False
        if "format" in rule:
            parse = {"date": date.fromisoformat, "date-time": datetime.fromisoformat}[rule["format"]]
            try:
                parse(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
            except ValueError:
                return False
    elif type(value) in (int, float):
        if not rule.get("minimum", value) <= value <= rule.get("maximum", value):
            return False

    for keyword, test in (("oneOf", lambda xs: sum(xs) == 1), ("anyOf", any), ("allOf", all)):
        if keyword in rule and not test(_matches(branch, value, definitions) for branch in rule[keyword]):
            return False
    if "not" in rule and _matches(rule["not"], value, definitions):
        return False
    return ("if" not in rule or not _matches(rule["if"], value, definitions)
            or _matches(rule.get("then", {}), value, definitions))


def valid_service(service):
    definitions = _schema()["$defs"]
    return _matches(definitions["service"], service, definitions)
