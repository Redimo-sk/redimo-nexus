# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Invented memory records for exercising the module without a database."""
from collections import Counter
import datetime as dt
import re

TAG_SETS = (("guide", "operations"), ("operations",), ("reference",))


def fixture(n):
    date = dt.date(2026, 1, 1) + dt.timedelta(days=(n - 1) % 15)
    return {"id": n, "title": f"Sample knowledge record {n}",
            "content": "An invented note about " + ("observations." if n % 3 else "maintenance."),
            "date": date, "tags": TAG_SETS[n % len(TAG_SETS)],
            "author": "reviewer" if n % 2 else "assistant",
            "verified_at": dt.datetime.combine(date, dt.time(8))}


RECORDS = tuple(fixture(n) for n in range(61, 0, -1))


def matches(row, criteria):
    return (("tag" not in criteria or criteria["tag"] in row["tags"])
            and ("from" not in criteria or row["date"] >= criteria["from"])
            and ("to" not in criteria or row["date"] <= criteria["to"]))


class Synthetic:
    def __init__(self, api):
        pass

    def records(self, ctx, criteria, query, after, take):
        words = set(re.findall(r"\w+", query.casefold()))
        rows = []
        for row in RECORDS:
            if (after is not None and row["id"] >= after) or not matches(row, criteria):
                continue
            haystack = set(re.findall(r"\w+", (row["title"] + " " + row["content"]).casefold()))
            if not query or words & haystack:
                rows.append(row)
                if len(rows) == take:
                    break
        return rows

    def record(self, ctx, record_id):
        return next((row for row in RECORDS if row["id"] == record_id), None)

    def overview(self, ctx, criteria, take):
        tags, dates = Counter(), Counter()
        for row in RECORDS:
            if matches(row, criteria):
                tags.update(row["tags"])
                dates.update([row["date"]])
        return sorted(tags.items())[:take], sorted(dates.items(), reverse=True)[:take]
