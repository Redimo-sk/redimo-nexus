# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Provider-side operations. Only the trusted, local Nexus runtime may call these functions.

The runtime supplies the authorized binding from the current instance (never browser fields),
checks the pinned installed binary, owns the private PTY, keyring, profile and DB transaction.
No local account store, HTTP endpoint, token handling, prompt, or implicit fallback here.
"""
from dataclasses import dataclass
from uuid import UUID

PROVIDER = "antigravity"
PERSONAL = "oauth-personal"
BIN = "/opt/redimo-nexus/providers/antigravity-1.5.26/agy"
# The host gives all three commands the same private HOME, XDG paths and keyring.
LOGIN = (BIN, "acp", "--login", "--log-file", "/dev/null",
         "--include-default-customizations=false")
ACP = (BIN, "acp", "--stdio", "--log-file", "/dev/null",
       "--include-default-customizations=false")
USAGE = (BIN, "usage", "--json")


def _uuid(s):
    try:
        return isinstance(s, str) and str(UUID(s)) == s and UUID(s).int != 0
    except ValueError:
        return False


@dataclass(frozen=True)
class Binding:
    # Instance-local opaque references from the host, never Google account names.
    instance: str
    owner: str
    connection: str
    generation: str

    def __post_init__(self):
        if not all(_uuid(ref) for ref in (self.instance, self.connection, self.generation)):
            raise ValueError("invalid_binding")
        if type(self.owner) is not str or not self.owner:
            raise ValueError("invalid_owner")


@dataclass(frozen=True)
class Receipt:
    # Trusted server-side evidence, not a public request DTO.
    binding: Binding
    attempt: str
    account_ref: str
    method: str
    terminal_exit: int
    provider_verified: bool
    user_selected: bool
    native_state: str = "signed_in_profile_unverified"
    receipt_id: str | None = None
    profile_ref: str | None = None

    @property
    def external_account_verified(self):
        return False

def valid_login(binding,attempt,r):
    return (type(r) is Receipt and r.binding==binding and r.attempt==attempt and _uuid(attempt)
            and _uuid(r.account_ref) and r.method==PERSONAL and type(r.terminal_exit) is int
            and r.terminal_exit==0 and r.provider_verified is True and r.user_selected is True
            and r.native_state=="signed_in_profile_unverified")


def start(host, binding):
    """Host checks owner, empty profile/keyring and installed digest atomically before opening.
    The opaque attempt returned by the host is scoped to the view and consumed exactly once.
    Terminal input, authorization URL and code travel only inside the private terminal.
    """
    return host.open_private_login(binding, PROVIDER, PERSONAL, LOGIN)


def complete(host, binding, attempt):
    """Do not register an account on an exit code, an ACP handshake or a browser assertion."""
    if not _uuid(attempt):
        return False
    r = host.private_receipt(binding, attempt)
    if not valid_login(binding,attempt,r):
        return False
    # In a single transaction the host checks actor, binding, attempt, generation and receipt again,
    # consumes the receipt and creates only this local connection. A stale/duplicate returns False.
    return host.activate_once(r) is True


def disconnect(host, binding):
    # Host invalidates the generation and revokes just this grant, then closes this connection's
    # processes and private keyring. It must not log out a global provider account or erase history.
    return host.disconnect_one(binding, PROVIDER, PERSONAL) is True


def _snapshot(binding, status, reason):
    return {"version": 1, "services": [{"provider_id": PROVIDER, "connection_id": binding.connection,
            "connection_label": "Antigravity "+binding.connection[-8:], "service_id": "cli", "access_mode": "subscription", "service_label": "Antigravity CLI",
            "windows": [{"window_id": "service", "label": "KvĂłta sluĹľby", "status": status, "reason": reason}]}]}


def limits(host, binding):
    """v1 source. Only run `usage --json` in the same bound personal client/profile as login.
    The host discards raw output locally; the released adapter has no verified positive JSON
    shape for an authenticated account. Unknown shape intentionally cannot publish quantities.
    Host must also compare the binding+generation at persistence/projection time. A rebind in
    flight returns an empty view, which the caller must use to clear previously shown rows.
    """
    state = host.personal_state(binding, PROVIDER, PERSONAL)
    if state == "not_visible":
        return {"version": 1, "services": []}
    if state == "disconnected":
        return _snapshot(binding, "unavailable", "not_connected")
    if state != "active":
        return _snapshot(binding, "unknown", "ambiguous_profile")
    # Optional supported source. Never pass the general status-line payload (email, paths, etc.).
    read_quota = getattr(host, "private_quota_buckets", None)
    if callable(read_quota):
        from antigravity_quota import project
        try:
            evidence = read_quota(binding)
        except (OSError, TimeoutError, ValueError):
            if host.personal_state(binding, PROVIDER, PERSONAL) != "active":
                return {"version": 1, "services": []}
            return _snapshot(binding, "unavailable", "source_unavailable")
        if host.personal_state(binding, PROVIDER, PERSONAL) != "active":
            return {"version": 1, "services": []}
        if evidence is not None:
            return project(host, binding, evidence)
    try:
        bound, exit_code, has_json_object = host.private_usage_status(binding, USAGE)
    except (OSError, TimeoutError, ValueError):
        bound, exit_code, has_json_object = binding, None, False
    if host.personal_state(binding, PROVIDER, PERSONAL) != "active":
        return {"version": 1, "services": []}
    if bound != binding:
        return _snapshot(binding, "unknown", "ambiguous_profile")
    if type(exit_code) is not int or exit_code != 0 or has_json_object is not True:
        return _snapshot(binding, "unavailable", "source_unavailable")
    return _snapshot(binding, "unknown", "not_reported")
