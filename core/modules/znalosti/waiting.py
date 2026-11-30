# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Source availability when no approved projection is configured."""


class Waiting:
    def __init__(self, api):
        self.api = api

    def records(self, ctx, criteria, query, after, take):
        return None

    def record(self, ctx, record_id):
        raise self.api.ApiError(503, "dependency_down", "the knowledge records source is not configured")

    def overview(self, ctx, criteria, take):
        return None
