# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read the source-owned, approved projection through the core's SELECT-only context."""
import re

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
RECORD_COLUMNS = ("id", "title", "content", "date", "author", "verified_at")
TAG_COLUMNS = ("record_id", "tag")


def identifier(value):
    return isinstance(value, str) and IDENT.fullmatch(value) is not None


def validate_config(section):
    problems = []
    allowed = {"adapter", "schema", "records_table", "tags_table", "columns", "tag_columns"}
    if set(section) - allowed:
        problems.append("unknown key in the database adapter configuration")
    tables = ("records_table", "tags_table", "schema") if "schema" in section else ("records_table", "tags_table")
    for name in tables:
        if not identifier(section.get(name)):
            problems.append(name + " must be a plain SQL identifier")
    records, tags = section.get("records_table"), section.get("tags_table")
    if identifier(records) and identifier(tags) and records.casefold() == tags.casefold():
        problems.append("records_table and tags_table must be distinct")
    for name, keys in (("columns", RECORD_COLUMNS), ("tag_columns", TAG_COLUMNS)):
        mapping = section.get(name)
        if not isinstance(mapping, dict) or set(mapping) != set(keys):
            problems.append(name + " must map exactly: " + ", ".join(keys))
        elif not all(identifier(value) for value in mapping.values()):
            problems.append(name + " values must be plain SQL identifiers")
        elif len({value.casefold() for value in mapping.values()}) != len(keys):
            problems.append(name + " values must be distinct")
    return problems


def quote(value):
    return "`" + value + "`"


class Database:
    def __init__(self, api):
        self.api = api
        cfg = api.config
        prefix = quote(cfg["schema"]) + "." if "schema" in cfg else ""
        self.records_table = prefix + quote(cfg["records_table"])
        self.tags_table = prefix + quote(cfg["tags_table"])
        self.cols = {key: "r." + quote(value) for key, value in cfg["columns"].items()}
        self.tag_cols = {key: "t." + quote(value) for key, value in cfg["tag_columns"].items()}
        self.tag_join = f"{self.tag_cols['record_id']} = {self.cols['id']}"

    def read(self, ctx, sql, args):
        try:
            return ctx.db.all(sql, args)
        except (self.api.core.DependencyDown, self.api.core.pymysql.MySQLError):
            raise self.api.ApiError(503, "dependency_down", "the knowledge records source is unavailable",
                                    retryable=True) from None

    def predicates(self, criteria):
        where, args = [], []
        if "tag" in criteria:
            where.append(f"EXISTS (SELECT 1 FROM {self.tags_table} t WHERE {self.tag_join}"
                         f" AND {self.tag_cols['tag']} = %s)")
            args.append(criteria["tag"])
        for key, operator in (("from", ">="), ("to", "<=")):
            if key in criteria:
                where.append(f"{self.cols['date']} {operator} %s")
                args.append(criteria[key])
        return where, args

    def select_records(self, detail=False):
        fields = [f"{self.cols[key]} AS {quote(key)}" for key in RECORD_COLUMNS if detail or key != "content"]
        fields.append(f"(SELECT CASE WHEN COUNT(*) = 0 THEN '[]'"
                      f" ELSE JSON_ARRAYAGG({self.tag_cols['tag']} ORDER BY {self.tag_cols['tag']}) END"
                      f" FROM {self.tags_table} t WHERE {self.tag_join}) AS tags")
        return f"SELECT {', '.join(fields)} FROM {self.records_table} r"

    def records(self, ctx, criteria, query, after, take):
        where, args = self.predicates(criteria)
        if query:
            where.append(f"MATCH ({self.cols['title']}, {self.cols['content']}) AGAINST (%s IN NATURAL LANGUAGE MODE)")
            args.append(query)
        if after is not None:
            where.append(f"{self.cols['id']} < %s")
            args.append(after)
        clause = " WHERE " + " AND ".join(where) if where else ""
        sql = self.select_records() + clause + f" ORDER BY {self.cols['id']} DESC LIMIT %s"
        return self.read(ctx, sql, [*args, take])

    def record(self, ctx, record_id):
        sql = self.select_records(detail=True) + f" WHERE {self.cols['id']} = %s LIMIT 1"
        rows = self.read(ctx, sql, [record_id])
        return rows[0] if rows else None

    def overview(self, ctx, criteria, take):
        where, args = self.predicates(criteria)
        clause = " WHERE " + " AND ".join(where) if where else ""
        sql = f"""
            WITH matching AS (
                SELECT {self.cols['id']} AS id, {self.cols['date']} AS record_date
                FROM {self.records_table} r{clause}
            ),
            by_tag AS (
                SELECT {self.tag_cols['tag']} AS bucket, COUNT(*) AS count
                FROM matching m JOIN {self.tags_table} t ON {self.tag_cols['record_id']} = m.id
                GROUP BY {self.tag_cols['tag']} ORDER BY {self.tag_cols['tag']} LIMIT %s
            ),
            by_date AS (
                SELECT record_date AS bucket, COUNT(*) AS count
                FROM matching WHERE record_date IS NOT NULL
                GROUP BY record_date ORDER BY record_date DESC LIMIT %s
            )
            SELECT 'tag' AS kind, bucket, count FROM by_tag
            UNION ALL
            SELECT 'date' AS kind, CAST(bucket AS CHAR), count FROM by_date
        """
        rows = self.read(ctx, sql, [*args, take, take])
        tags = [(row["bucket"], row["count"]) for row in rows if row["kind"] == "tag"]
        tags.sort(key=lambda pair: pair[0] if isinstance(pair[0], str) else "")
        dates = sorted(((row["bucket"], row["count"]) for row in rows if row["kind"] == "date"), reverse=True)
        return tags, dates
