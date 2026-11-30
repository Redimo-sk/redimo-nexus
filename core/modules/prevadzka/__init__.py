# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Read-only operations and security data from installation-provided source views."""
from .routes import make_routes
from .sources import validate_config


def routes(api):
    return make_routes(api)
