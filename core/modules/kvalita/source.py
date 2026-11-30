# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Live SELECTs over the installation's configured quality read views."""
import re

from .shapes import FILTERS, OPTIONAL_COLUMNS, REQUIRED_COLUMNS, RESTRICTIONS, timestamp


IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
SENSITIVE_IDENTIFIER = re.compile(r"(?i)password|passwd|secret|token|apikey|api_key|private_key|credential|heslo|authentication_string")
SYSTEM_SCHEMAS = frozenset(("information_schema", "mysql", "performance_schema", "sys"))


def valid_identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) and not SENSITIVE_IDENTIFIER.search(value)


def validate_sources(sources):
    if not isinstance(sources, dict) or not sources:
        return ["sources must contain at least one dataset"]
    problems = []
    for name, source in sources.items():
        if name not in REQUIRED_COLUMNS:
            problems.append("sources contains an unknown dataset")
            continue
        if not isinstance(source, dict) or set(source) != {"table", "columns"}:
            problems.append("sources.%s must contain a table and columns" % name)
            continue
        table = source["table"]
        parts = table.split(".") if isinstance(table, str) else ()
        if len(parts) not in (1, 2) or not all(valid_identifier(part) for part in parts):
            problems.append("sources.%s.table must name a plain table or schema.table" % name)
        elif len(parts) == 2 and parts[0].lower() in SYSTEM_SCHEMAS:
            problems.append("sources.%s.table must be in an application schema" % name)
        columns = source["columns"]
        required = set(REQUIRED_COLUMNS[name])
        if not isinstance(columns, dict) or not required <= set(columns) or (
            set(columns) - required - set(OPTIONAL_COLUMNS.get(name, ()))
        ):
            problems.append("sources.%s.columns must map only the supported logical columns and include all required columns" % name)
        elif not all(valid_identifier(value) for value in columns.values()):
            problems.append("sources.%s.columns must use plain column identifiers" % name)
    if "measurements" in sources and "kpis" not in sources:
        problems.append("sources.measurements needs sources.kpis")
    return problems


def quoted(value):
    return "`%s`" % value


def as_char(expression):
    return "CAST(%s AS CHAR CHARACTER SET utf8mb4)" % expression


def exact(expression):
    return "BINARY " + as_char(expression)


class SqlProvider:
    def __init__(self, sources):
        self.tables = {
            name: ".".join(quoted(part) for part in source["table"].split("."))
            for name, source in sources.items()
        }
        self.columns = {
            name: {field: "t." + quoted(column) for field, column in source["columns"].items()}
            for name, source in sources.items()
        }

    def source(self, dataset):
        return "kvalita." + dataset

    def has(self, dataset):
        return dataset in self.tables

    def has_field(self, dataset, field):
        return field in self.columns[dataset]

    def select(self, dataset, fields):
        cols = self.columns[dataset]
        projection = []
        for field in (*fields, "measured_at"):
            expression = cols.get(field)
            if expression:
                if field in ("key", "risk_key", "rule_key", "owner", "status", "level", "unit"):
                    expression = as_char(expression)
                projection.append("%s AS %s" % (expression, quoted(field)))
        return "SELECT %s FROM %s AS t" % (", ".join(projection), self.tables[dataset])

    def predicates(self, dataset):
        cols = self.columns[dataset]
        where = ["LENGTH(%s) BETWEEN 1 AND 160" % as_char(cols["key"])]
        if dataset in RESTRICTIONS:
            where.append("%s = 1" % cols[RESTRICTIONS[dataset]])
        return where

    def list(self, ctx, dataset, fields, salt):
        cols = self.columns[dataset]
        where, args = self.predicates(dataset), []
        if "status" in ctx.params:
            where.append("%s = %%s" % exact(cols["status"]))
            args.append(ctx.params["status"])
        if "owner" in ctx.params:
            where.append("LOWER(SHA2(CONCAT(%%s, %s), 256)) = %%s" % as_char(cols["owner"]))
            args.extend((salt, ctx.params["owner"]))
        return ctx.page(self.select(dataset, fields), where, args, [(exact(cols["key"]), "key", "str")])

    def detail(self, ctx, dataset, fields, key):
        sql = self.select(dataset, fields) + " WHERE %s = %%s LIMIT 1" % exact(self.columns[dataset]["key"])
        return ctx.db.one(sql, (key,))

    def filters(self, ctx, dataset):
        cols = self.columns[dataset]
        where = " AND ".join(self.predicates(dataset))
        return {
            field: ctx.db.all(
                "SELECT %s AS `value`, MAX(%s) AS measured_at FROM %s AS t WHERE %s "
                "AND %s IS NOT NULL AND %s <= %%s GROUP BY `value` ORDER BY `value`" %
                (exact(cols[field]), cols["measured_at"], self.tables[dataset], where, cols[field], cols["measured_at"]),
                (timestamp(ctx.now),)
            )
            for field in FILTERS[dataset]
        }

    def measurements(self, ctx, keys):
        cols = self.columns["measurements"]
        key = exact(cols["kpi_key"])
        placeholders = ", ".join("%s" for _ in keys)
        # A measurement ID breaks timestamp ties without duplicating catalog rows.
        sql = (
            "SELECT kpi_key, `value`, measured_at FROM ("
            "SELECT %s AS kpi_key, %s AS `value`, %s AS measured_at, "
            "ROW_NUMBER() OVER (PARTITION BY %s ORDER BY %s DESC, %s DESC) AS rank_no "
            "FROM %s AS t WHERE %s IN (%s) AND %s <= %%s"
            ") AS ranked WHERE rank_no = 1"
        ) % (as_char(cols["kpi_key"]), cols["value"], cols["measured_at"], key, cols["measured_at"],
             cols["id"], self.tables["measurements"], key, placeholders, cols["measured_at"])
        return {row["kpi_key"]: row for row in ctx.db.all(sql, (*keys, timestamp(ctx.now)))}
