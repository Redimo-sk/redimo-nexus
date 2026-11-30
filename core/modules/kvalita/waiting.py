# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Availability for an installation that has not supplied a quality data source."""


class WaitingProvider:
    def has(self, dataset):
        return False

    def source(self, dataset):
        return "kvalita." + dataset
