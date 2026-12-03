# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""One narrow contract over the release's native provider applications.

Every operation delegates to the module that already implements it for that provider.
This module installs nothing, keeps no session and no sign-in of its own, and leaves
l0_catalog.API_APPS and SUBSCRIPTION_APPS as the registries they are. An operation with
no implementation in this release raises UnsupportedOperation. See docs/provider-adapter.md.
"""
import re
from typing import Protocol, runtime_checkable

import claude_native
import codex_adapter
import kimi_native
import l0_catalog
import meta_api_native
import provider_observations
import provider_prepare
import qwen_native

KEYS = ("codex", "claude", "grok", "qwen", "meta", "mistral", "deepseek", "kimi", "groq", "cerebras")
MODES = ("subscription", "api", "interactive")
OPERATIONS = ("application", "install_status", "request_install", "login_begin", "login_status",
              "probe", "send", "reset_thread", "limits", "disconnect", "uninstall")
# Modules each key delegates to. A method application joins only when the release packages it.
DELEGATES = {
    "codex": ("codex_adapter",), "claude": ("claude_native",), "grok": ("grok_native", "grok_account"),
    "qwen": ("qwen_native", "qwen_subscription"), "meta": ("meta_api_native", "meta_subscription"),
    "mistral": ("mistral_native", "mistral_chat"), "deepseek": ("deepseek_native",),
    "kimi": ("kimi_native",), "groq": ("groq_native", "groq_chat"), "cerebras": ("cerebras_sdk",),
}

UNAVAILABLE = "unavailable"
NOT_INSTALLED = "not_installed"
INSTALL_PENDING = "install_pending"
INSTALLED = "installed"
LOGIN_PENDING = "login_pending"
READY = "ready"
RECONNECT_REQUIRED = "reconnect_required"
UNVERIFIED = "unverified"
FAILED = "failed"
EXPIRED = "expired"
UNKNOWN = "unknown"
STATES = (UNAVAILABLE, NOT_INSTALLED, INSTALL_PENDING, INSTALLED, LOGIN_PENDING, READY,
          RECONNECT_REQUIRED, UNVERIFIED, FAILED, EXPIRED, UNKNOWN)
# provider_prepare.status and request_install. "available" there means the installer can run.
INSTALL_STATES = {"available": NOT_INSTALLED, "pending": INSTALL_PENDING, "failed": FAILED,
                  "unavailable": UNAVAILABLE}
# login_state of codex_adapter, grok_account, kimi_native, qwen_subscription and meta_subscription,
# plus the two values the owner console adds itself.
LOGIN_STATES = {"idle": INSTALLED, "pending": LOGIN_PENDING, "ready": READY, "failed": FAILED,
                "expired": EXPIRED, "unverified": UNVERIFIED,
                "reconnect_required": RECONNECT_REQUIRED, "unavailable": UNAVAILABLE}
# Flows of provider-access.json. A new flow needs a decision here before it gets a mode.
ACCOUNT_FLOWS = ("device_code", "browser")
KEY_FLOWS = ("api_key",)
GUIDE_FLOWS = ("hosted_app", "hosted_service", "cloud_identity")
# The only native, non-inference limit readings (provider_observations.collect).
MEASURED = (("codex", "subscription"), ("meta", "subscription"))
_TOKEN = re.compile(r"[a-z0-9_]{1,64}")


class AdapterError(RuntimeError):
    """A fixed code. detail is a fixed token of the delegate or None, never free text."""
    code = "adapter_error"

    def __init__(self, detail=None, **context):
        super().__init__(self.code)
        self.detail = detail if isinstance(detail, str) and _TOKEN.fullmatch(detail) else None
        self.context = context


class UnknownProvider(AdapterError):
    code = "unknown_provider"


class UnsupportedOperation(AdapterError):
    code = "unsupported_operation"


class InvalidRequest(AdapterError):
    code = "invalid_request"


class ApplicationUnavailable(AdapterError):
    code = "application_unavailable"


class TaskNotAllowed(AdapterError):
    code = "task_not_allowed"


class NotConnected(AdapterError):
    code = "not_connected"


class AlreadyConnected(AdapterError):
    code = "already_connected"


class LoginFailed(AdapterError):
    code = "login_failed"


class ProviderCallFailed(AdapterError):
    code = "provider_call_failed"


class CatalogueMismatch(AdapterError):
    code = "catalogue_mismatch"


def mode_of(entry):
    """subscription or api for a route Nexus can drive, interactive for the owner's own terminal, else None."""
    flow, routed = entry["flow"], entry["nexus_mode"]
    if flow not in ACCOUNT_FLOWS + KEY_FLOWS + GUIDE_FLOWS or routed not in ("subscription", "api", None):
        raise CatalogueMismatch("unknown_access_flow")
    if flow in GUIDE_FLOWS:
        return None
    return routed or "interactive"


def allowed_task(prompt):
    """The one assignment the native applications accept in this release."""
    from manager_bootstrap import is_public_brief
    from onboarding import BRIEF
    return isinstance(prompt, str) and (prompt == BRIEF or is_public_brief(prompt))


def _state(value, table):
    return table.get(value, UNKNOWN) if isinstance(value, str) else UNKNOWN


@runtime_checkable
class ProviderContract(Protocol):
    """The eleven operations and the statement of what is supported. ProviderAdapter implements it for every key."""
    key: str

    def capabilities(self): ...
    def application(self, method=None): ...
    def install_status(self, method=None): ...
    def request_install(self, method=None, *, install_consent=False): ...
    def login_begin(self, method): ...
    def login_status(self, method, *, confirmed=None): ...
    def probe(self, mode, method=None, *, credential=None, model=None, api_consent=False): ...
    def send(self, prompt, mode, method=None): ...
    def reset_thread(self, mode=None, method=None): ...
    def limits(self, mode="subscription", *, seat_id=None, connection_generation=None): ...
    def disconnect(self, mode, method=None): ...
    def uninstall(self, method=None): ...


class ProviderAdapter:
    def __init__(self, key):
        self.key = key

    # Catalogue reading. Nothing below is cached: the registries stay the single source.
    def _entries(self, mode=None):
        result = []
        for entry in l0_catalog.access_catalogue()[self.key]["methods"]:
            if entry["id"] in l0_catalog.METHOD_APPS and self.key not in l0_catalog.API_APPS:
                continue  # A method application the release does not package.
            if mode is None or mode_of(entry) == mode:
                result.append(entry)
        return result

    def _code_modes(self):
        """Modes with an executable route, as l0_catalog.application reports them for an installed app."""
        key = self.key
        if key in ("codex", "kimi", "meta"):
            return ("subscription", "api")
        if key == "claude":
            return ("api",)
        if key in ("groq", "mistral"):
            return ("api",) if key in l0_catalog.API_APPS else ()
        if key in l0_catalog.API_APPS:
            return ("subscription", "api") if key in l0_catalog.SUBSCRIPTION_APPS else ("api",)
        return ()

    def _can_login(self, entry, mode):
        if entry["flow"] in KEY_FLOWS:
            return False
        if self.key == "kimi":
            return entry["id"] == "kimi_device"
        if self.key == "codex":
            return mode == "subscription"
        return mode == "subscription" and self.key in l0_catalog.SUBSCRIPTION_APPS

    def _target(self, entry=None):
        detail = l0_catalog.METHOD_APPS.get(entry["id"]) if entry else None
        return detail[2] if detail else self.key

    def capabilities(self):
        """What this release's code really implements, for each mode. Independent of what is installed."""
        result = {}
        for mode in MODES:
            entries = self._entries(mode)
            supported = dict.fromkeys(OPERATIONS, False)
            routed = bool(entries) and (mode == "interactive" or mode in self._code_modes())
            if routed:
                supported["application"] = supported["install_status"] = True
                supported["request_install"] = any(provider_prepare.packaged(self._target(e)) for e in entries)
            if routed and mode != "interactive":
                supported["login_begin"] = any(self._can_login(e, mode) for e in entries)
                supported["login_status"] = supported["send"] = supported["disconnect"] = True
                supported["probe"] = any(e["flow"] in KEY_FLOWS for e in entries)
                supported["limits"] = (self.key, mode) in MEASURED
            result[mode] = {"methods": [e["id"] for e in entries] if routed else [], "operations": supported}
        return result

    def _require(self, operation, mode, reason=None):
        if mode not in MODES:
            raise InvalidRequest("unsupported_mode", key=self.key, operation=operation)
        if not self.capabilities()[mode]["operations"][operation]:
            raise UnsupportedOperation(reason, key=self.key, operation=operation, mode=mode)

    def _select(self, mode, method):
        """The owner console's rule for a missing method (onboarding.Onboarding.invoke)."""
        offered = self._entries(mode)
        if method is None and self.key == "qwen" and mode != "interactive":
            method = "qwen_account" if mode == "subscription" else qwen_native.DEFAULT_METHOD
        if method is None and len(offered) == 1:
            method = offered[0]["id"]
        entry = next((e for e in offered if e["id"] == method), None)
        if entry is None:
            raise InvalidRequest("select_access_method", key=self.key, mode=mode)
        return entry

    def _method(self, operation, method):
        entry = next((e for e in self._entries() if e["id"] == method), None)
        if entry is None:
            raise InvalidRequest("select_access_method", key=self.key, operation=operation)
        mode = mode_of(entry)
        if mode is None:
            raise UnsupportedOperation("guide_only_method", key=self.key, operation=operation)
        return entry, mode

    def _app(self, entry):
        detail = l0_catalog.METHOD_APPS.get(entry["id"])
        return l0_catalog.application(self.key, entry["id"] if detail else None)

    def _require_app(self, entry, mode):
        _, installed, modes = self._app(entry)
        if not installed or mode not in modes:
            raise ApplicationUnavailable(key=self.key, mode=mode)

    def _ready(self, mode, method):
        """onboarding.Onboarding.ready, line for line."""
        key = self.key
        _, installed, modes = l0_catalog.application(key, method)
        if not installed or mode not in modes:
            return False
        if key == "qwen":
            if method is None:
                method = "qwen_account" if mode == "subscription" else qwen_native.DEFAULT_METHOD
            if method != "qwen_account":
                return mode == qwen_native.cloud_mode(method) and qwen_native.ready(method)
            return mode == "subscription" and l0_catalog.SUBSCRIPTION_APPS[key].ready()
        if key == "kimi":
            return kimi_native.ready(method)
        if key == "codex":
            return codex_adapter.ready(mode)
        if mode == "subscription" and key in l0_catalog.SUBSCRIPTION_APPS:
            return l0_catalog.SUBSCRIPTION_APPS[key].ready()
        if key in ("claude", "meta"):
            return (claude_native if key == "claude" else meta_api_native).ready()
        return key in l0_catalog.API_APPS and l0_catalog.API_APPS[key].ready()

    def _still_ready(self, mode, method):
        try:
            return bool(self._ready(mode, method))
        except Exception:
            return False

    def _failure(self, error, operation, mode, method):
        if isinstance(error, AdapterError):
            return error
        token = error.args[0] if error.args else None
        context = dict(key=self.key, operation=operation, mode=mode)
        if operation == "send":
            if isinstance(token, str) and re.fullmatch(r"unsupported_[a-z]+_task", token):
                return TaskNotAllowed(token, **context)
            if not self._still_ready(mode, method):
                return NotConnected(token, **context)
        elif operation == "probe" and isinstance(error, ValueError):
            return InvalidRequest(token, **context)
        elif operation == "login_begin":
            return (AlreadyConnected if self._still_ready(mode, method) else LoginFailed)(token, **context)
        return ProviderCallFailed(token, **context)

    def _installed(self, operation, method):
        """The application behind a method, or the provider's own when no method is named."""
        if method is None:
            return None, bool(l0_catalog.application(self.key)[1])
        entry, mode = self._method(operation, method)
        self._require(operation, mode)
        return entry, bool(self._app(entry)[1])

    # The contract.
    def application(self, method=None):
        if method is not None:
            self._require("application", self._method("application", method)[1])
        title, installed, modes = l0_catalog.application(self.key, method)
        return {"title": title, "installed": bool(installed), "modes": list(modes)}

    def install_status(self, method=None):
        entry, installed = self._installed("install_status", method)
        if installed:
            return {"state": INSTALLED, "native": None}
        native = provider_prepare.status(self._target(entry))
        return {"state": _state(native, INSTALL_STATES), "native": native}

    def request_install(self, method=None, *, install_consent=False):
        """Asks the existing installer only. It is never a second installer."""
        if install_consent is not True:
            raise InvalidRequest("installation_requires_consent", key=self.key, operation="request_install")
        entry, installed = self._installed("request_install", method)
        if installed:
            return {"state": INSTALLED, "native": None}
        native = provider_prepare.request_install(self._target(entry))
        return {"state": _state(native, INSTALL_STATES), "native": native}

    def login_begin(self, method):
        entry, mode = self._method("login_begin", method)
        self._require("login_begin", mode)
        if not self._can_login(entry, mode):
            raise UnsupportedOperation("no_account_login_for_method", key=self.key, operation="login_begin", mode=mode)
        self._require_app(entry, mode)
        key = self.key
        try:
            if key == "kimi":
                return kimi_native.begin()
            if key == "codex":
                return codex_adapter.begin()
            return l0_catalog.SUBSCRIPTION_APPS[key].begin()
        except Exception as error:
            raise self._failure(error, "login_begin", mode, method) from None

    def login_status(self, method, *, confirmed=None):
        """confirmed=False is the caller's knowledge that this process holds no confirmed connection."""
        entry, mode = self._method("login_status", method)
        self._require("login_status", mode)
        key = self.key
        _, installed, modes = self._app(entry)
        if not installed or mode not in modes:
            return {"state": UNAVAILABLE, "ready": False, "native": "unavailable"}
        try:
            if key == "kimi":
                native = kimi_native.status(method)
            elif key == "codex" and mode == "subscription":
                lifecycle = codex_adapter.login_state()
                if lifecycle == "ready" and confirmed is False:
                    return {"state": RECONNECT_REQUIRED, "ready": False, "native": "reconnect_required",
                            "account_verified": True}
                native = {"ready": lifecycle == "ready", "login_state": lifecycle}
            elif mode == "subscription" and entry["flow"] not in KEY_FLOWS and key in l0_catalog.SUBSCRIPTION_APPS:
                native = l0_catalog.SUBSCRIPTION_APPS[key].status()
            else:
                ready = bool(self._ready(mode, method))
                return {"state": READY if ready else INSTALLED, "ready": ready, "native": None}
        except Exception as error:
            raise self._failure(error, "login_status", mode, method) from None
        result = {"state": _state(native.get("login_state"), LOGIN_STATES), "ready": native.get("ready") is True,
                  "native": native.get("login_state")}
        if "account_verified" in native:
            result["account_verified"] = native["account_verified"]
        return result

    def probe(self, mode, method=None, *, credential=None, model=None, api_consent=False):
        """The consented, possibly billed model check that connects a key method. Account logins have none."""
        self._require("probe", mode)
        entry = self._select(mode, method)
        method = entry["id"]
        if entry["flow"] not in KEY_FLOWS:
            raise UnsupportedOperation("no_model_probe_for_account_login", key=self.key, operation="probe", mode=mode)
        if api_consent is not True:
            raise InvalidRequest("api_consent_required", key=self.key, operation="probe")
        if not isinstance(credential, str) or not isinstance(model, str):
            raise InvalidRequest("credential_and_model_required", key=self.key, operation="probe")
        self._require_app(entry, mode)
        key = self.key
        try:
            if key == "kimi":
                kimi_native.connect(credential, model, method)
            elif key == "qwen" and method in qwen_native.CLOUD_ENDPOINTS:
                qwen_native.connect(credential, model, method)
            elif key == "codex":
                codex_adapter.connect_api(credential, model, api_consent=True)
            elif key in ("claude", "meta"):
                (claude_native if key == "claude" else meta_api_native).finish(credential, model, api_consent=True)
            elif key in l0_catalog.API_APPS:
                l0_catalog.API_APPS[key].connect(credential, model)
            else:
                raise ApplicationUnavailable(key=key, mode=mode)
        except Exception as error:
            raise self._failure(error, "probe", mode, method) from None
        return {"state": READY, "ready": True, "native": None}

    def send(self, prompt, mode, method=None):
        """Delegates to the existing plan and keeps its limit: only the release's public first assignment."""
        self._require("send", mode)
        entry = self._select(mode, method)
        method = entry["id"]
        if not allowed_task(prompt):
            raise TaskNotAllowed(key=self.key, operation="send", mode=mode)
        self._require_app(entry, mode)
        key = self.key
        try:
            if key == "kimi":
                return kimi_native.plan(prompt, method)
            if key == "qwen" and method in qwen_native.CLOUD_ENDPOINTS:
                return qwen_native.plan(prompt, method)
            if key == "codex":
                return codex_adapter.plan(prompt, mode)
            if mode == "subscription" and key in l0_catalog.SUBSCRIPTION_APPS:
                return l0_catalog.SUBSCRIPTION_APPS[key].plan(prompt)
            if key in ("claude", "meta") and mode == "api":
                return (claude_native if key == "claude" else meta_api_native).plan(prompt)
            if key in l0_catalog.API_APPS and mode == "api":
                return l0_catalog.API_APPS[key].plan(prompt)
            raise ApplicationUnavailable(key=key, mode=mode)
        except Exception as error:
            raise self._failure(error, "send", mode, method) from None

    def reset_thread(self, mode=None, method=None):
        """No native module keeps a resumable thread: each plan is one isolated turn."""
        raise UnsupportedOperation("no_thread_in_native_application", key=self.key, operation="reset_thread", mode=mode)

    def limits(self, mode="subscription", *, seat_id=None, connection_generation=None):
        """A reading where the release has one, otherwise an explicit unknown. Never a model turn."""
        if mode not in MODES:
            raise InvalidRequest("unsupported_mode", key=self.key, operation="limits")
        if mode == "interactive":
            return {"status": UNKNOWN, "reason": "not_measured_in_owner_terminal", "source": None,
                    "observed_at": None, "windows": [], "binding": None}
        try:
            observed = provider_observations.collect(self.key, mode, seat_id=seat_id,
                                                     connection_generation=connection_generation)
        except ValueError:
            raise InvalidRequest("invalid_connection_binding", key=self.key, operation="limits") from None
        status = observed["status"] if observed["status"] in ("observed", "unavailable") else UNKNOWN
        reason = {"observed": None, "unavailable": "native_reading_unavailable"}.get(status, "no_native_measurement")
        result = dict(observed, status=status, reason=reason)
        return result

    def disconnect(self, mode, method=None):
        self._require("disconnect", mode)
        entry = self._select(mode, method)
        method = entry["id"]
        self._require_app(entry, mode)
        key = self.key
        try:
            if key == "kimi":
                kimi_native.disconnect(method)
            elif key == "qwen" and method in qwen_native.CLOUD_ENDPOINTS:
                qwen_native.disconnect()
            elif key == "codex":
                codex_adapter.disconnect(mode)
            elif mode == "subscription" and key in l0_catalog.SUBSCRIPTION_APPS:
                l0_catalog.SUBSCRIPTION_APPS[key].disconnect()
            elif key in ("claude", "meta"):
                (claude_native if key == "claude" else meta_api_native).disconnect()
            elif key in l0_catalog.API_APPS:
                l0_catalog.API_APPS[key].disconnect()
        except Exception as error:
            raise self._failure(error, "disconnect", mode, method) from None
        return {"state": INSTALLED, "ready": False, "native": None}

    def uninstall(self, method=None):
        """The installer has one fixed request, install. There is no removal route."""
        raise UnsupportedOperation("no_uninstall_route", key=self.key, operation="uninstall")


_ADAPTERS = {key: ProviderAdapter(key) for key in KEYS}


def adapter(key):
    found = _ADAPTERS.get(key) if isinstance(key, str) else None
    if found is None:
        raise UnknownProvider()
    return found


def capabilities(key=None):
    if key is not None:
        return adapter(key).capabilities()
    return {name: _ADAPTERS[name].capabilities() for name in KEYS}


def check_catalogue():
    """Every catalogue key has an adapter and every method a known mode. Raises CatalogueMismatch."""
    catalogue = l0_catalog.access_catalogue()
    if set(catalogue) != set(KEYS) or set(DELEGATES) != set(KEYS):
        raise CatalogueMismatch("provider_without_adapter")
    for key in KEYS:
        for entry in catalogue[key]["methods"]:
            mode_of(entry)
        if not set(_ADAPTERS[key]._code_modes()) <= {mode_of(e) for e in _ADAPTERS[key]._entries()}:
            raise CatalogueMismatch("route_without_access_method")
    for method, detail in l0_catalog.METHOD_APPS.items():
        if detail[0] not in KEYS or not any(e["id"] == method for e in catalogue[detail[0]]["methods"]):
            raise CatalogueMismatch("method_application_without_method")
    return True
