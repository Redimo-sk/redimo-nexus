# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""M1 routes and source availability for the quality register."""
import base64
import binascii
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESSIV

from . import masking, shapes
from .source import SqlProvider
from .synthetic import SyntheticProvider
from .waiting import WaitingProvider


LISTS = {
    "kpis": "KPI catalog and latest measurements",
    "nonconformities": "Open nonconformities and their related records",
    "risks": "Risk register",
    "audits": "Audits",
    "reviews": "Management reviews",
    "rules": "Rules in force",
}
DETAILS = {"risks": ("risk", "Risk detail"), "rules": ("rule", "Rule detail")}
PARAMS = {
    "status": ("text:64", "exact status code from the status state"),
    "owner": ("text:64", "owner filter value returned in the masked owner state"),
    "filters": ("enum:1", "include available filter options from the source in meta.kvalita_filters"),
}


def make_routes(api):
    adapter = api.config.get("adapter", "waiting")
    if adapter == "sql":
        provider = SqlProvider(api.config["sources"])
    elif adapter == "synthetic":
        provider = SyntheticProvider(api.core)
    else:
        provider = WaitingProvider()
    quality = Quality(api, provider)
    routes = []
    for dataset, description in LISTS.items():
        params = {field: PARAMS[field] for field in (*shapes.FILTERS[dataset], "filters")} if dataset in shapes.FILTERS else {}
        routes.append(api.Route("kvalita." + dataset, "/kvalita/" + dataset, quality.list_handler(dataset),
                                description, params, listing=True, audit=False))
    for dataset, (name, description) in DETAILS.items():
        routes.append(api.Route("kvalita." + name, "/kvalita/" + dataset + "/{key}", quality.detail_handler(dataset),
                                description, audit=False, sensitive=True))
    return routes


class Quality:
    def __init__(self, api, provider):
        self.api = api
        self.provider = provider
        self.owner_salt = secrets.token_hex(32)
        self.cursor_cipher = AESSIV(AESSIV.generate_key(bit_length=256))
        self.source_errors = (api.core.DependencyDown, api.core.pymysql.MySQLError)

    def list_handler(self, dataset):
        def handler(ctx):
            return self.list(ctx, dataset)
        return handler

    def detail_handler(self, dataset):
        def handler(ctx):
            return self.detail(ctx, dataset)
        return handler

    def availability(self, ctx, dataset, reason=None):
        source = self.provider.source(dataset)
        if reason:
            ctx.meta_extra["kvalita"] = shapes.state(self.api, ctx, None, None, source, reason)
        else:
            ctx.meta_extra["kvalita"] = shapes.state(self.api, ctx, True, ctx.now, source)

    def read_cursor(self, ctx):
        pos = ctx.params["cursor"]
        if len(pos) != 1 or not isinstance(pos[0], str):
            raise self.api.ApiError(400, "invalid_request", "cursor is not valid for this list")
        try:
            token = base64.b64decode(pos[0], altchars=b"-_", validate=True)
            key = self.cursor_cipher.decrypt(token, [ctx.route.name.encode("ascii")]).decode("utf-8")
        except (InvalidTag, binascii.Error, UnicodeError, ValueError):
            raise self.api.ApiError(400, "invalid_request", "cursor is not valid for this list") from None
        # Ctx.page expects a decoded key. The outer core cursor binds the token to its route.
        ctx.params["cursor"] = [key]

    def write_cursor(self, ctx, rows, page):
        if page["next_cursor"]:
            # The cursor may cross a malformed source key. Keep its contents private and the ETag stable.
            encrypted = self.cursor_cipher.encrypt(rows[-1]["key"].encode("utf-8"), [ctx.route.name.encode("ascii")])
            token = base64.urlsafe_b64encode(encrypted).decode("ascii")
            page["next_cursor"] = self.api.core.enc_cursor(ctx.route.name, [token])

    def empty_list(self, ctx, dataset, reason):
        self.availability(ctx, dataset, reason)
        return 200, [], {"limit": shapes.page_size(ctx), "next_cursor": None}

    def list(self, ctx, dataset):
        if "status" in ctx.params and not masking.identifier(self.api, ctx.params["status"], masking.CODE):
            raise self.api.ApiError(400, "invalid_request", "invalid status filter")
        if "owner" in ctx.params and not masking.OWNER_FILTER.fullmatch(ctx.params["owner"]):
            raise self.api.ApiError(400, "invalid_request", "invalid owner filter")
        if "cursor" in ctx.params:
            self.read_cursor(ctx)
        if not self.provider.has(dataset):
            return self.empty_list(ctx, dataset, "waiting_for_source")
        try:
            rows, page = self.provider.list(ctx, dataset, shapes.FIELDS[dataset], self.owner_salt)
            if "filters" in ctx.params:
                ctx.meta_extra["kvalita_filters"] = self.filters(ctx, dataset)
        except self.source_errors:
            return self.empty_list(ctx, dataset, "source_unavailable")
        self.availability(ctx, dataset)
        self.write_cursor(ctx, rows, page)
        data = [shapes.record(self.api, ctx, dataset, row, self.provider, self.owner_salt) for row in rows]
        if dataset == "kpis":
            self.add_measurements(ctx, rows, data)
        return 200, data, page

    def filters(self, ctx, dataset):
        source = self.provider.source(dataset)
        return {
            field: [option for option in (
                shapes.field_state(self.api, ctx, field, row["value"], row["measured_at"], source, self.owner_salt)
                for row in rows
            ) if option["value"] is not None]
            for field, rows in self.provider.filters(ctx, dataset).items()
        }

    def add_measurements(self, ctx, catalog, data):
        source = self.provider.source("measurements")
        keys = [row["key"] for row in catalog if masking.identifier(self.api, row["key"], masking.KEY)]
        reason, results = "waiting_for_source", {}
        if self.provider.has("measurements"):
            reason = "not_measured"
            if keys:
                try:
                    results = self.provider.measurements(ctx, keys)
                except self.source_errors:
                    reason = "source_unavailable"
        for row, result in zip(catalog, data):
            item = results.get(row["key"], {})
            result["value"] = shapes.field_state(self.api, ctx, "value", item.get("value"),
                                                 item.get("measured_at"), source, self.owner_salt, reason)

    def detail(self, ctx, dataset):
        if not self.provider.has(dataset):
            self.availability(ctx, dataset, "waiting_for_source")
            return 200, None, None
        key = masking.identifier(self.api, ctx.args["key"], masking.KEY)
        if key is None:
            raise self.api.ApiError(404, "not_found", "quality record not found")
        fields = shapes.FIELDS[dataset] + (("content",) if dataset == "rules" else ())
        try:
            row = self.provider.detail(ctx, dataset, fields, key)
        except self.source_errors:
            self.availability(ctx, dataset, "source_unavailable")
            return 200, None, None
        if row is None:
            raise self.api.ApiError(404, "not_found", "quality record not found")
        self.availability(ctx, dataset)
        return 200, shapes.record(self.api, ctx, dataset, row, self.provider, self.owner_salt, detail=True), None
