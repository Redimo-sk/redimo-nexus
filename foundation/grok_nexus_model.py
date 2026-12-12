# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Model boundary of B1 "Grok v Nexuse": one answer of Grok on the holder's subscription.

This is the only function a test replaces (a stub of the model's answer); everything around it is the product.
It uses the existing Grok adapter of the manager (provider_application + provider_bridge_catalog["grok"], i.e. Grok
Build over ACP with --tools '' and the denied tool list of grok_native): the model gets the prompt only, no tools, no
shell and no MCP. The login method is always "subscription" (the holder's Grok login, kept by A1 in the holder's home);
an API key or paid on-demand usage is never used or enabled here. Each bot has its own provider conversation (its
stable conversation UUID), never the manager's.

meraj reads the holder's included Grok usage for the B1 limits from the same profile under the same lock as a turn
(so never during a bot's turn): only the billing request of the pinned Grok application (grok_billing.read), no
prompt, no model turn. This code writes nothing to the profile; the result is the percentage and the reset only.
"""
import os
from pathlib import Path


class Failure(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _application(setup):
    from provider_application import Connection, ProviderApplication
    from provider_bridge_catalog import PROVIDERS
    m = setup["model"]
    try:
        owner_state = Path(m["owner_state"])
        state = owner_state.stat()
        if not owner_state.is_absolute() or state.st_uid != os.geteuid() or state.st_mode & 0o022:
            raise Failure("profil_drzitela")
        app = ProviderApplication(PROVIDERS["grok"], Connection(setup["conversation"], "grok", "subscription", m["account"], "bot"),
                                  owner_state)
    except Failure:
        raise
    except (OSError, KeyError, TypeError, ValueError):
        raise Failure("profil_drzitela") from None
    if app.provider.available is not None and not app.provider.available():
        raise Failure("grok_nedostupny")
    return app


def odpovedz(setup, prompt):
    """Answer text for one prompt, or Failure(code)."""
    from bridge_link import fit_reply
    from provider_application import ProviderOutcomeUnknown
    app = _application(setup)
    try:
        with app.locked_profile():
            return fit_reply(app.reply(prompt))
    except ProviderOutcomeUnknown:
        raise Failure("vysledok_neisty") from None
    except Exception:
        raise Failure("grok_zlyhal") from None


def meraj(setup):
    """{"used_pct": 0-100, "resets_at": epoch seconds, "measured_ms": epoch ms} of the holder's included Grok usage,
    or Failure(code). The observation time is taken right after the billing request, still under the profile lock,
    so a later reading of another process can never look older than this one (R7 0090)."""
    import time
    import grok_billing
    app = _application(setup)
    try:
        with app.locked_profile():
            window = grok_billing.read(app.profile)
            measured_ms = int(time.time() * 1000)
    except Exception:
        raise Failure("meranie_zlyhalo") from None
    if not isinstance(window, dict):
        raise Failure("meranie_bez_okna")
    used, reset = window.get("used_pct"), window.get("resets_at")
    if type(used) not in (int, float) or not 0 <= used <= 100 or type(reset) is not int:
        raise Failure("meranie_bez_okna")
    return {"used_pct": used, "resets_at": reset, "measured_ms": measured_ms}
