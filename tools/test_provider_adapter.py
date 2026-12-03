# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""The adapter contract against the access catalogue, l0_catalog and the native modules. No account, no network."""
import ast
import importlib
import inspect
import json
import re
import subprocess
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, patch

FOUNDATION = Path(__file__).resolve().parents[1] / "foundation"
sys.path.insert(0, str(FOUNDATION))
import agent_dispatch
import l0_catalog as catalog
import provider_adapter as pa
import provider_prepare
from onboarding import BRIEF, Onboarding

# key, mode, method -> delegate module, extra positional arguments of its plan.
PLAN = {
    ("codex", "subscription", "chatgpt_device"): ("codex_adapter", ("subscription",)),
    ("codex", "api", "openai_api"): ("codex_adapter", ("api",)),
    ("claude", "api", "anthropic_api"): ("claude_native", ()),
    ("grok", "subscription", "grok_device"): ("grok_account", ()),
    ("grok", "api", "xai_api"): ("grok_native", ()),
    ("qwen", "subscription", "qwen_account"): ("qwen_subscription", ()),
    ("qwen", "subscription", "qwen_cloud_intl_token"): ("qwen_native", ("qwen_cloud_intl_token",)),
    ("qwen", "subscription", "qwen_cloud_cn_token"): ("qwen_native", ("qwen_cloud_cn_token",)),
    ("qwen", "api", "qwen_cloud_intl_standard"): ("qwen_native", ("qwen_cloud_intl_standard",)),
    ("qwen", "api", "qwen_cloud_cn_standard"): ("qwen_native", ("qwen_cloud_cn_standard",)),
    ("meta", "subscription", "meta_device"): ("meta_subscription", ()),
    ("meta", "api", "meta_api"): ("meta_api_native", ()),
    ("kimi", "subscription", "kimi_device"): ("kimi_native", ("kimi_device",)),
    ("kimi", "subscription", "kimi_membership_key"): ("kimi_native", ("kimi_membership_key",)),
    ("kimi", "api", "moonshot_api"): ("kimi_native", ("moonshot_api",)),
    ("deepseek", "api", "deepseek_headless_api"): ("deepseek_native", ()),
    ("cerebras", "api", "cerebras_sdk_api"): ("cerebras_sdk", ()),
    ("groq", "api", "groq_mcp_api"): ("groq_chat", ()),
    ("mistral", "api", "mistral_agents_api"): ("mistral_chat", ()),
}
# Account sign-in: method -> delegate module of begin and of the status reading.
LOGIN = {"chatgpt_device": "codex_adapter", "grok_device": "grok_account", "qwen_account": "qwen_subscription",
         "meta_device": "meta_subscription", "kimi_device": "kimi_native"}
# Key methods: method -> delegate module, function and how the method and consent are passed.
PROBE = {
    "openai_api": ("codex_adapter", "connect_api", (), {"api_consent": True}),
    "anthropic_api": ("claude_native", "finish", (), {"api_consent": True}),
    "xai_api": ("grok_native", "connect", (), {}),
    "qwen_cloud_intl_token": ("qwen_native", "connect", ("qwen_cloud_intl_token",), {}),
    "qwen_cloud_cn_token": ("qwen_native", "connect", ("qwen_cloud_cn_token",), {}),
    "qwen_cloud_intl_standard": ("qwen_native", "connect", ("qwen_cloud_intl_standard",), {}),
    "qwen_cloud_cn_standard": ("qwen_native", "connect", ("qwen_cloud_cn_standard",), {}),
    "meta_api": ("meta_api_native", "finish", (), {"api_consent": True}),
    "kimi_membership_key": ("kimi_native", "connect", ("kimi_membership_key",), {}),
    "moonshot_api": ("kimi_native", "connect", ("moonshot_api",), {}),
    "deepseek_headless_api": ("deepseek_native", "connect", (), {}),
    "cerebras_sdk_api": ("cerebras_sdk", "connect", (), {}),
    "groq_mcp_api": ("groq_chat", "connect", (), {}),
    "mistral_agents_api": ("mistral_chat", "connect", (), {}),
}
INTERACTIVE = {"claude": ["claude_personal"], "grok": ["grok_browser"], "mistral": ["mistral_account", "mistral_api"],
               "groq": ["groq_reference_tui"]}
GUIDES = {"claude": ["bedrock", "foundry", "claude_aws"], "grok": ["grok_cloud"], "groq": ["groqcloud_info"],
          "cerebras": ["cerebras_code_info"]}
# Every function whose result decides "installed" in l0_catalog.application.
PRESENCE = (("codex_adapter", "available"), ("claude_native", "available"), ("claude_native", "installed"),
            ("kimi_native", "available"), ("meta_api_native", "available"), ("qwen_native", "available"),
            ("grok_native", "available"), ("deepseek_native", "available"), ("cerebras_sdk", "available"),
            ("groq_native", "installed"), ("mistral_native", "installed"), ("groq_chat", "available"),
            ("mistral_chat", "available"))
STATEFUL = ("codex_adapter", "grok_account", "kimi_native", "qwen_subscription", "meta_subscription")


def module(name):
    return importlib.import_module(name)


def packaged(key):
    """Groq and Mistral have an executable route only when the release ships their method application."""
    return key not in ("groq", "mistral") or key in catalog.API_APPS


def routes():
    return [route for route in PLAN if packaged(route[0])]


def subscription_flags():
    sql = (FOUNDATION / "provider-catalog.sql").read_text(encoding="utf-8")
    found = dict((key, int(flag)) for flag, key in re.findall(
        r"SELECT id,\d+,'[^']*','[^']*',([01]) FROM provider WHERE provider_key='([a-z]+)'", sql))
    assert set(found) == set(pa.KEYS), found
    return found


def call(adapter, operation, mode, method):
    if operation == "application":
        return adapter.application(method)
    if operation == "install_status":
        return adapter.install_status(method)
    if operation == "request_install":
        return adapter.request_install(method, install_consent=True)
    if operation == "login_begin":
        return adapter.login_begin(method)
    if operation == "login_status":
        return adapter.login_status(method)
    if operation == "probe":
        return adapter.probe(mode, method, credential="key", model="model", api_consent=True)
    if operation == "send":
        return adapter.send(BRIEF, mode, method)
    if operation == "reset_thread":
        return adapter.reset_thread(mode, method)
    if operation == "limits":
        return adapter.limits(mode)
    if operation == "disconnect":
        return adapter.disconnect(mode, method)
    return adapter.uninstall(method)


def assigned_states(name):
    """String states a module assigns to its login state or passes to its own _clear."""
    def values(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.IfExp):
            return values(node.body) | values(node.orelse)
        return set()

    def state_target(node):
        if isinstance(node, ast.Subscript):
            node = node.value
        return isinstance(node, ast.Name) and node.id in ("_state", "state", "outcome")

    found = set()
    for node in ast.walk(ast.parse((FOUNDATION / (name + ".py")).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and any(state_target(target) for target in node.targets):
            found |= values(node.value)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_clear"
              and node.args):
            found |= values(node.args[-1])
    return found


class Contract(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(provider_prepare, "status", return_value="available"))

    def present(self, value=True):
        """Every native application reports the given presence. Nothing is executed."""
        stack = self.enterContext(ExitStack())
        for name, function in PRESENCE:
            stack.enter_context(patch.object(module(name), function, return_value=value))
        return stack

    def slot(self, key):
        cursor = MagicMock()
        cursor.fetchall.return_value = [{"provider_key": key, "display_name": key, "selector_label": key,
                                         "console_url": "https://example.test/", "position": 1,
                                         "subscription_mode": subscription_flags()[key]}]
        return catalog.catalogue(cursor, key)[0]

    # The contract itself.
    def test_contract_names_the_eleven_operations(self):
        self.assertEqual(len(pa.OPERATIONS), 11)
        self.assertEqual(len(set(pa.OPERATIONS)), 11)
        for key in pa.KEYS:
            self.assertIsInstance(pa.adapter(key), pa.ProviderContract)
        self.assertNotIsInstance(object(), pa.ProviderContract)
        for operation in pa.OPERATIONS + ("capabilities",):
            self.assertEqual(inspect.signature(getattr(pa.ProviderContract, operation)),
                             inspect.signature(getattr(pa.ProviderAdapter, operation)), operation)

    def test_documents_state_what_capabilities_state(self):
        root = FOUNDATION.parent / "docs"
        for path, no, unmeasured in ((root / "provider-adapter.md", "no", "unknown"),
                                     (root / "sk" / "adapter-poskytovatelov.md", "nie", "neznáme")):
            rows = {}
            for line in path.read_text(encoding="utf-8").splitlines():
                cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
                if len(cells) == 9 and cells[0] in pa.KEYS and cells[1] in pa.MODES:
                    rows[(cells[0], cells[1])] = cells[2:]
            expected = {(key, mode) for key in pa.KEYS for mode in pa.MODES if pa.capabilities(key)[mode]["methods"]}
            if all(packaged(key) for key in ("groq", "mistral")):
                self.assertEqual(set(rows), expected, path.name)
            for (key, mode), cells in rows.items():
                if (key, mode) not in expected:
                    continue
                capability = pa.capabilities(key)[mode]
                self.assertEqual(re.findall(r"`([a-z_]+)`", cells[0]), capability["methods"], (path.name, key, mode))
                stated = dict(zip(("login_begin", "login_status", "probe", "send", "disconnect"),
                                  (cell != no for cell in cells[1:6])))
                stated["limits"] = cells[6] != unmeasured
                self.assertEqual(stated, {name: capability["operations"][name] for name in stated}, (path.name, key, mode))
                for name in ("application", "install_status", "request_install"):
                    self.assertTrue(capability["operations"][name], (key, mode, name))

    # The registry and the catalogue.
    def test_ten_keys_and_every_method_has_one_place(self):
        access = catalog.access_catalogue()
        self.assertEqual(set(pa.KEYS), set(access))
        self.assertEqual(len(pa.KEYS), 10)
        self.assertTrue(pa.check_catalogue())
        for key in pa.KEYS:
            self.assertIs(pa.adapter(key), pa.adapter(key))
            self.assertEqual(pa.adapter(key).key, key)
            capability = pa.capabilities(key)
            self.assertEqual(set(capability), set(pa.MODES))
            placed = [m for mode in pa.MODES for m in capability[mode]["methods"]] + GUIDES.get(key, [])
            expected = [m["id"] for m in access[key]["methods"]
                        if packaged(key) or m["id"] not in catalog.METHOD_APPS]
            self.assertEqual(sorted(placed), sorted(expected), key)
            self.assertEqual(capability["interactive"]["methods"], INTERACTIVE.get(key, []), key)
            for mode in pa.MODES:
                self.assertEqual(set(capability[mode]["operations"]), set(pa.OPERATIONS))
            for name in pa.DELEGATES[key]:
                self.assertTrue((FOUNDATION / (name + ".py")).is_file(), name)
        # The owner's own terminal is exactly where the catalogue shows a command and routes nothing.
        commands = {key: [m["id"] for m in access[key]["methods"] if m["nexus_mode"] is None and "command" in m]
                    for key in pa.KEYS}
        self.assertEqual({key: value for key, value in commands.items() if value}, INTERACTIVE)
        self.assertEqual(sorted(route for route in PLAN if packaged(route[0])),
                         sorted((key, mode, method) for key in pa.KEYS for mode in ("subscription", "api")
                                for method in pa.capabilities(key)[mode]["methods"]))
        for name in (None, "google", "gemini", 5, ""):
            with self.assertRaises(pa.UnknownProvider):
                pa.adapter(name)

    def test_capabilities_match_l0_catalog(self):
        self.present()
        for key in pa.KEYS:
            capability = pa.capabilities(key)
            sends = [mode for mode in ("subscription", "api") if capability[mode]["operations"]["send"]]
            reported = list(catalog.application(key)[2])
            for method, detail in catalog.METHOD_APPS.items():
                if detail[0] == key and key in catalog.API_APPS:
                    reported += [mode for mode in catalog.application(key, method)[2] if mode not in reported]
            self.assertEqual(sorted(sends), sorted(reported), key)
            slot = self.slot(key)
            self.assertEqual(slot["modes"], sends, key)
            self.assertTrue(slot["app_installed"], key)
            for mode in ("subscription", "api"):
                offered = [m["id"] for m in slot["access"]["methods"] if m["nexus_mode"] == mode]
                self.assertEqual(capability[mode]["methods"], offered if mode in sends else [], (key, mode))
                operations = capability[mode]["operations"]
                flows = {m["flow"] for m in slot["access"]["methods"] if m["nexus_mode"] == mode}
                self.assertEqual(operations["probe"], mode in sends and "api_key" in flows, (key, mode))
                self.assertEqual(operations["login_begin"],
                                 mode in sends and any(m in LOGIN for m in offered), (key, mode))
                for name in ("login_status", "disconnect", "application", "install_status"):
                    self.assertEqual(operations[name], mode in sends, (key, mode, name))
                self.assertFalse(operations["reset_thread"] or operations["uninstall"])
            if sends:
                self.assertEqual(subscription_flags()[key] == 1, "subscription" in sends, key)
            title, installed, modes = catalog.application(key)
            self.assertEqual(pa.adapter(key).application(),
                             {"title": title, "installed": bool(installed), "modes": list(modes)})
        self.assertEqual(pa.capabilities("claude")["subscription"]["methods"], [])
        self.assertFalse(any(pa.capabilities("claude")["interactive"]["operations"][name]
                             for name in ("send", "login_begin", "login_status", "probe", "disconnect", "limits")))

    def test_release_without_method_applications(self):
        kept = {key: app for key, app in catalog.API_APPS.items() if key not in ("groq", "mistral")}
        with patch.dict(catalog.API_APPS, kept, clear=True):
            self.assertTrue(pa.check_catalogue())
            for key in ("groq", "mistral"):
                capability = pa.capabilities(key)
                self.assertEqual(capability["api"]["methods"], [])
                self.assertFalse(any(capability["api"]["operations"].values()))
                self.assertFalse(any(capability["subscription"]["operations"].values()))
                self.assertEqual(capability["interactive"]["methods"], INTERACTIVE[key])
                for operation in ("send", "probe", "disconnect"):
                    with self.assertRaises(pa.UnsupportedOperation):
                        call(pa.adapter(key), operation, "api", None)

    def test_new_catalogue_key_without_adapter_is_refused(self):
        access = json.loads(json.dumps(catalog.access_catalogue()))
        access["newprovider"] = {"application": "New", "methods": [
            {"id": "new_api", "flow": "api_key", "nexus_mode": "api"}]}
        with patch.object(catalog, "access_catalogue", return_value=access):
            with self.assertRaises(pa.CatalogueMismatch) as refused:
                pa.check_catalogue()
            self.assertEqual(refused.exception.detail, "provider_without_adapter")
        access = json.loads(json.dumps(catalog.access_catalogue()))
        access["grok"]["methods"][0]["flow"] = "passkey"
        with patch.object(catalog, "access_catalogue", return_value=access):
            with self.assertRaises(pa.CatalogueMismatch):
                pa.check_catalogue()
            with self.assertRaises(pa.CatalogueMismatch):
                pa.capabilities("grok")
        access = json.loads(json.dumps(catalog.access_catalogue()))
        access["deepseek"]["methods"] = [m for m in access["deepseek"]["methods"] if m["nexus_mode"] != "api"]
        with patch.object(catalog, "access_catalogue", return_value=access):
            with self.assertRaises(pa.CatalogueMismatch):
                pa.check_catalogue()

    def test_import_leaves_the_catalogue_as_it_was(self):
        script = """
import json, sys
sys.path.insert(0, sys.argv[1])
import l0_catalog as c
def view():
    apps = {k: (c.application(k), [c.application(k, m) for m in sorted(c.METHOD_APPS)]) for k in sorted(c.access_catalogue())}
    return (id(c.API_APPS), id(c.SUBSCRIPTION_APPS), id(c.METHOD_APPS), id(c.application), id(c.catalogue),
            sorted((k, v.__name__) for k, v in c.API_APPS.items()), sorted((k, v.__name__) for k, v in c.SUBSCRIPTION_APPS.items()),
            json.dumps(c.METHOD_APPS, sort_keys=True), json.dumps(apps, sort_keys=True), json.dumps(c.access_catalogue(), sort_keys=True),
            [(n, id(getattr(sys.modules[n], f))) for n in sorted(sys.modules) if n.endswith(("_native", "_adapter", "_account", "_subscription", "_chat", "_sdk", "_prepare"))
             for f in ("available", "installed", "ready", "plan", "status", "request_install") if hasattr(sys.modules[n], f)])
before = view()
import provider_adapter
print("same" if view() == before else "changed")
"""
        result = subprocess.run([sys.executable, "-B", "-c", script, str(FOUNDATION)], capture_output=True,
                                text=True, timeout=120)
        self.assertEqual((result.returncode, result.stdout.strip()), (0, "same"), result.stderr[-400:])

    def test_installer_and_dispatch_know_the_same_names(self):
        targets = set(pa.KEYS) | {detail[2] for detail in catalog.METHOD_APPS.values()}
        self.assertLessEqual(targets, set(provider_prepare.APPS))
        self.assertEqual(set(agent_dispatch.PROBED_API_METHODS), set(pa.KEYS))
        for key, method in agent_dispatch.PROBED_API_METHODS.items():
            self.assertIn(method, PROBE)
            if packaged(key):
                self.assertIn(method, pa.capabilities(key)["api"]["methods"], key)
                self.assertTrue(pa.capabilities(key)["api"]["operations"]["probe"], key)

    # Installation: the existing installer only.
    def test_install_delegates_to_provider_prepare(self):
        self.present(False)
        natives = {"available": pa.NOT_INSTALLED, "pending": pa.INSTALL_PENDING, "failed": pa.FAILED,
                   "unavailable": pa.UNAVAILABLE, "surprise": pa.UNKNOWN}
        self.assertEqual({k: v for k, v in natives.items() if k != "surprise"}, pa.INSTALL_STATES)
        for key in pa.KEYS:
            adapter = pa.adapter(key)
            for native, state in natives.items():
                with patch.object(provider_prepare, "status", return_value=native) as status:
                    self.assertEqual(adapter.install_status(), {"state": state, "native": native})
                    status.assert_called_once_with(key)
                with patch.object(provider_prepare, "request_install", return_value=native) as install:
                    for consent in (False, None, 1, "yes"):
                        with self.assertRaises(pa.InvalidRequest):
                            adapter.request_install(install_consent=consent)
                    install.assert_not_called()
                    self.assertEqual(adapter.request_install(install_consent=True), {"state": state, "native": native})
                    install.assert_called_once_with(key)
        for key, method in (("groq", "groq_mcp_api"), ("mistral", "mistral_agents_api")):
            if not packaged(key):
                continue
            target = catalog.METHOD_APPS[method][2]
            with patch.object(provider_prepare, "request_install", return_value="pending") as install, \
                    patch.object(provider_prepare, "status", return_value="pending") as status:
                self.assertEqual(pa.adapter(key).request_install(method, install_consent=True)["state"],
                                 pa.INSTALL_PENDING)
                self.assertEqual(pa.adapter(key).install_status(method)["state"], pa.INSTALL_PENDING)
                install.assert_called_once_with(target)
                status.assert_called_once_with(target)
        for key, guides in GUIDES.items():
            for method in guides:
                for operation in ("application", "install_status", "request_install", "login_begin", "login_status"):
                    with self.assertRaises(pa.UnsupportedOperation, msg=(key, method, operation)) as refused:
                        call(pa.adapter(key), operation, None, method)
                    self.assertEqual(refused.exception.detail, "guide_only_method")
        self.present(True)
        with patch.object(provider_prepare, "request_install") as install, patch.object(provider_prepare, "status") as status:
            for key in pa.KEYS:
                self.assertEqual(pa.adapter(key).install_status(), {"state": pa.INSTALLED, "native": None})
                self.assertEqual(pa.adapter(key).request_install(install_consent=True)["state"], pa.INSTALLED)
            install.assert_not_called()
            status.assert_not_called()

    # States.
    def test_every_native_login_state_is_mapped(self):
        expected = {"idle": "installed", "pending": "login_pending", "ready": "ready", "failed": "failed",
                    "expired": "expired", "unverified": "unverified", "reconnect_required": "reconnect_required",
                    "unavailable": "unavailable"}
        self.assertEqual(pa.LOGIN_STATES, expected)
        self.assertLessEqual(set(expected.values()) | set(pa.INSTALL_STATES.values()) | {pa.UNKNOWN}, set(pa.STATES))
        self.assertEqual(len(set(pa.STATES)), len(pa.STATES))
        used = set()
        for name in STATEFUL:
            states = assigned_states(name)
            self.assertLessEqual({"idle", "ready", "failed"}, states, name)
            self.assertLessEqual(states, set(expected), name)
            used |= states
        self.assertEqual(used, {"idle", "pending", "ready", "failed", "expired", "unverified"})

    def test_login_status_reads_the_native_state(self):
        self.present()
        for method, name in LOGIN.items():
            key, mode = next((k, m) for k, m, meth in PLAN if meth == method)
            for native, state in list(pa.LOGIN_STATES.items())[:6] + [("surprise", pa.UNKNOWN)]:
                answer = {"ready": native == "ready", "login_state": native}
                target = "login_state" if key == "codex" else "status"
                with patch.object(module(name), target, return_value=native if key == "codex" else answer) as read:
                    status = pa.adapter(key).login_status(method)
                    self.assertEqual(status, {"state": state, "ready": native == "ready", "native": native}, method)
                    read.assert_called_once_with(*((method,) if key == "kimi" else ()))
        with patch.object(module("meta_subscription"), "status",
                          return_value={"ready": False, "login_state": "unverified", "account_verified": True}):
            self.assertEqual(pa.adapter("meta").login_status("meta_device"),
                             {"state": pa.UNVERIFIED, "ready": False, "native": "unverified", "account_verified": True})
        with patch.object(module("codex_adapter"), "login_state", return_value="ready"):
            self.assertEqual(pa.adapter("codex").login_status("chatgpt_device", confirmed=False),
                             {"state": pa.RECONNECT_REQUIRED, "ready": False, "native": "reconnect_required",
                              "account_verified": True})
            for confirmed in (None, True):
                self.assertEqual(pa.adapter("codex").login_status("chatgpt_device", confirmed=confirmed)["state"], pa.READY)
        with patch.object(module("codex_adapter"), "login_state", return_value="pending"):
            self.assertEqual(pa.adapter("codex").login_status("chatgpt_device", confirmed=False)["state"], pa.LOGIN_PENDING)

    def test_readiness_is_the_owner_console_rule(self):
        for value in (True, False):
            self.present()
            stack = self.enterContext(ExitStack())
            for name in sorted({PLAN[route][0] for route in routes()}):
                stack.enter_context(patch.object(module(name), "ready", return_value=value))
                if hasattr(module(name), "status") and name != "codex_adapter":
                    stack.enter_context(patch.object(module(name), "status",
                                                     return_value={"ready": value, "login_state": "ready" if value else "idle"}))
            stack.enter_context(patch.object(module("codex_adapter"), "login_state", return_value="ready" if value else "idle"))
            for key, mode, method in routes():
                status = pa.adapter(key).login_status(method)
                self.assertEqual(status["ready"], Onboarding.ready(key, mode, method), (key, mode, method))
                self.assertEqual(status["ready"], value, (key, mode, method))
                self.assertEqual(status["state"], pa.READY if value else pa.INSTALLED, (key, mode, method))
            stack.close()
        self.present(False)
        for key, mode, method in routes():
            self.assertEqual(pa.adapter(key).login_status(method), {"state": pa.UNAVAILABLE, "ready": False, "native": "unavailable"})
            self.assertFalse(Onboarding.ready(key, mode, method))
            for operation in ("send", "disconnect"):
                with self.assertRaises(pa.ApplicationUnavailable, msg=(key, mode, method, operation)):
                    call(pa.adapter(key), operation, mode, method)

    # Sign-in, the key probe and disconnect.
    def test_account_login_delegates_to_begin(self):
        self.present()
        for method, name in LOGIN.items():
            key = next(k for k, _, meth in PLAN if meth == method)
            challenge = {"url": "https://example.test/device", "code": "ABCD-EFGH"}
            with patch.object(module(name), "begin", return_value=challenge) as begin:
                self.assertIs(pa.adapter(key).login_begin(method), challenge)
                begin.assert_called_once_with()
            for ready, error in ((True, pa.AlreadyConnected), (False, pa.LoginFailed)):
                with patch.object(module(name), "begin", side_effect=RuntimeError("Voľný text od aplikácie")), \
                        patch.object(pa.ProviderAdapter, "_ready", return_value=ready):
                    with self.assertRaises(error) as failed:
                        pa.adapter(key).login_begin(method)
                    self.assertIsNone(failed.exception.detail)
                    self.assertEqual(str(failed.exception), error.code)
        for key, mode, method in routes():
            if method not in LOGIN:
                with self.assertRaises(pa.UnsupportedOperation, msg=method):
                    pa.adapter(key).login_begin(method)
        for key in pa.KEYS:
            with self.assertRaises(pa.InvalidRequest):
                pa.adapter(key).login_begin("no_such_method")

    def test_key_probe_delegates_to_connect(self):
        self.present()
        for key, mode, method in routes():
            adapter = pa.adapter(key)
            if method not in PROBE:
                with self.assertRaises(pa.UnsupportedOperation, msg=method) as refused:
                    adapter.probe(mode, method, credential="key", model="model", api_consent=True)
                self.assertIn(refused.exception.detail, (None, "no_model_probe_for_account_login"))
                continue
            name, function, extra, keywords = PROBE[method]
            with patch.object(module(name), function, return_value={"model": "model"}) as connect:
                for consent in (False, None, 1):
                    with self.assertRaises(pa.InvalidRequest):
                        adapter.probe(mode, method, credential="key", model="model", api_consent=consent)
                for credential, model in ((None, "model"), ("key", None), (b"key", "model")):
                    with self.assertRaises(pa.InvalidRequest):
                        adapter.probe(mode, method, credential=credential, model=model, api_consent=True)
                connect.assert_not_called()
                self.assertEqual(adapter.probe(mode, method, credential="key", model="model", api_consent=True),
                                 {"state": pa.READY, "ready": True, "native": None})
                connect.assert_called_once_with("key", "model", *extra, **keywords)
            with patch.object(module(name), function, side_effect=ValueError("invalid_" + key + "_key")):
                with self.assertRaises(pa.InvalidRequest) as refused:
                    adapter.probe(mode, method, credential="key", model="model", api_consent=True)
                self.assertEqual(refused.exception.detail, "invalid_" + key + "_key")
            with patch.object(module(name), function, side_effect=RuntimeError("Aplikácia nepotvrdila spojenie.")):
                with self.assertRaises(pa.ProviderCallFailed) as failed:
                    adapter.probe(mode, method, credential="key", model="model", api_consent=True)
                self.assertIsNone(failed.exception.detail)

    def test_disconnect_delegates(self):
        self.present()
        expected = {"codex_adapter": lambda mode, method: (mode,), "kimi_native": lambda mode, method: (method,)}
        for key, mode, method in routes():
            name = PLAN[(key, mode, method)][0]
            with patch.object(module(name), "disconnect") as disconnect:
                self.assertEqual(pa.adapter(key).disconnect(mode, method), {"state": pa.INSTALLED, "ready": False, "native": None})
                disconnect.assert_called_once_with(*expected.get(name, lambda mode, method: ())(mode, method))

    # The assignment.
    def test_send_delegates_to_plan_and_keeps_its_limit(self):
        self.present()
        for key, mode, method in routes():
            name, extra = PLAN[(key, mode, method)]
            others = sorted({PLAN[route][0] for route in routes()} - {name})
            with ExitStack() as stack:
                plan = stack.enter_context(patch.object(module(name), "plan", return_value="Plán."))
                idle = [stack.enter_context(patch.object(module(other), "plan")) for other in others]
                self.assertEqual(pa.adapter(key).send(BRIEF, mode, method), "Plán.")
                plan.assert_called_once_with(BRIEF, *extra)
                for foreign in ("Urob niečo iné.", BRIEF + " ", "", None, 7, BRIEF.encode()):
                    with self.assertRaises(pa.TaskNotAllowed, msg=(key, mode, method)) as refused:
                        pa.adapter(key).send(foreign, mode, method)
                    self.assertEqual(refused.exception.code, "task_not_allowed")
                plan.assert_called_once()
                with patch("manager_bootstrap.is_public_brief", side_effect=lambda text: text == "Verejná príručka."):
                    self.assertEqual(pa.adapter(key).send("Verejná príručka.", mode, method), "Plán.")
                self.assertEqual(plan.call_count, 2)
                for other in idle:
                    other.assert_not_called()

    def test_send_selects_the_method_like_the_console(self):
        self.present()
        with patch.object(module("qwen_subscription"), "plan", return_value="a") as account, \
                patch.object(module("qwen_native"), "plan", return_value="b") as cloud:
            self.assertEqual(pa.adapter("qwen").send(BRIEF, "subscription"), "a")
            self.assertEqual(pa.adapter("qwen").send(BRIEF, "api"), "b")
            account.assert_called_once_with(BRIEF)
            cloud.assert_called_once_with(BRIEF, module("qwen_native").DEFAULT_METHOD)
        with patch.object(module("kimi_native"), "plan", return_value="k") as plan:
            with self.assertRaises(pa.InvalidRequest) as refused:
                pa.adapter("kimi").send(BRIEF, "subscription")
            self.assertEqual(refused.exception.detail, "select_access_method")
            self.assertEqual(pa.adapter("kimi").send(BRIEF, "api"), "k")
            plan.assert_called_once_with(BRIEF, "moonshot_api")
        for key in pa.KEYS:
            for mode, method in (("api", "no_such_method"), ("subscription", "no_such_method")):
                if pa.capabilities(key)[mode]["operations"]["send"]:
                    with self.assertRaises(pa.InvalidRequest):
                        pa.adapter(key).send(BRIEF, mode, method)
            with self.assertRaises(pa.InvalidRequest):
                pa.adapter(key).send(BRIEF, "premium")

    def test_send_failures_have_fixed_codes(self):
        self.present()
        for key, mode, method in routes():
            name = PLAN[(key, mode, method)][0]
            cases = ((RuntimeError("Najprv pripoj účet."), False, pa.NotConnected, None),
                     (RuntimeError(key + "_call_failed"), True, pa.ProviderCallFailed, key + "_call_failed"),
                     (OSError(5, "/run/redimo-nexus/secret"), True, pa.ProviderCallFailed, None),
                     (ValueError("unsupported_" + key + "_task"), True, pa.TaskNotAllowed, "unsupported_" + key + "_task"))
            for raised, ready, error, detail in cases:
                with patch.object(module(name), "plan", side_effect=raised), \
                        patch.object(pa.ProviderAdapter, "_ready", return_value=ready):
                    with self.assertRaises(error, msg=(key, mode, method)) as failed:
                        pa.adapter(key).send(BRIEF, mode, method)
                    self.assertEqual(failed.exception.detail, detail)
                    self.assertEqual(str(failed.exception), error.code)
                    self.assertIsNone(failed.exception.__cause__)
                    self.assertTrue(failed.exception.__suppress_context__)
                    self.assertNotIn("secret", repr(failed.exception.args))
        codes = [cls.code for cls in (pa.AdapterError, pa.UnknownProvider, pa.UnsupportedOperation, pa.InvalidRequest,
                                      pa.ApplicationUnavailable, pa.TaskNotAllowed, pa.NotConnected, pa.AlreadyConnected,
                                      pa.LoginFailed, pa.ProviderCallFailed, pa.CatalogueMismatch)]
        self.assertEqual(codes, ["adapter_error", "unknown_provider", "unsupported_operation", "invalid_request",
                                 "application_unavailable", "task_not_allowed", "not_connected", "already_connected",
                                 "login_failed", "provider_call_failed", "catalogue_mismatch"])
        for text in ("Free text", "x" * 65, "with space", 5, None, "UPPER"):
            self.assertIsNone(pa.AdapterError(text).detail)

    # What the release does not implement.
    def test_unsupported_operations_never_pretend(self):
        self.present()
        with ExitStack() as stack:
            touched = [stack.enter_context(patch.object(module(name), function))
                       for name in sorted({PLAN[route][0] for route in PLAN} | set(LOGIN.values()))
                       for function in ("plan", "begin", "connect", "connect_api", "finish", "disconnect", "status", "login_state")
                       if hasattr(module(name), function)]
            for key in pa.KEYS:
                adapter, capability = pa.adapter(key), pa.capabilities(key)
                for operation in ("reset_thread", "uninstall"):
                    for mode in pa.MODES:
                        self.assertFalse(capability[mode]["operations"][operation])
                        with self.assertRaises(pa.UnsupportedOperation) as refused:
                            call(adapter, operation, mode, None)
                        self.assertEqual(refused.exception.code, "unsupported_operation")
                        self.assertEqual(refused.exception.context["operation"], operation)
                for mode in pa.MODES:
                    methods = capability[mode]["methods"]
                    for operation in ("probe", "send", "disconnect"):
                        if not capability[mode]["operations"][operation]:
                            for method in [None] + methods:
                                with self.assertRaises(pa.UnsupportedOperation, msg=(key, mode, operation, method)):
                                    call(adapter, operation, mode, method)
                    for operation in ("login_begin", "login_status"):
                        if not capability[mode]["operations"][operation]:
                            for method in methods:
                                with self.assertRaises(pa.UnsupportedOperation, msg=(key, mode, operation, method)):
                                    call(adapter, operation, mode, method)
            for mock in touched:
                mock.assert_not_called()
        claude = pa.adapter("claude")
        for mode in ("subscription", "interactive"):
            with self.assertRaises(pa.UnsupportedOperation):
                claude.send(BRIEF, mode)
        with self.assertRaises(pa.UnsupportedOperation):
            claude.login_begin("claude_personal")
        self.assertEqual(pa.capabilities("claude")["interactive"]["methods"], ["claude_personal"])
        self.assertTrue(pa.capabilities("claude")["interactive"]["operations"]["install_status"])
        self.assertEqual(claude.install_status("claude_personal")["state"], pa.INSTALLED)

    # Limits.
    def test_limits_delegate_where_a_reading_exists(self):
        measured = {("codex", "subscription"): ("codex_adapter", "read_subscription_windows",
                                                [{"window_key": "primary", "used_percent": 10, "window_minutes": 300, "resets_at": None}]),
                    ("meta", "subscription"): ("meta_subscription", "read_subscription_allowance",
                                               {"observed_at_ms": 1700000000000, "windows": [{"window_minutes": 300, "used_percent": 5, "resets_at": 1}]})}
        self.assertEqual(set(pa.MEASURED), set(measured))
        for key in pa.KEYS:
            for mode in ("subscription", "api"):
                supported = pa.capabilities(key)[mode]["operations"]["limits"]
                self.assertEqual(supported, (key, mode) in measured, (key, mode))
                if not supported:
                    with patch.object(module("codex_adapter"), "read_subscription_windows") as codex, \
                            patch.object(module("meta_subscription"), "read_subscription_allowance") as meta:
                        result = pa.adapter(key).limits(mode)
                        codex.assert_not_called()
                        meta.assert_not_called()
                    self.assertEqual((result["status"], result["reason"], result["windows"], result["observed_at"]),
                                     (pa.UNKNOWN, "no_native_measurement", [], None), (key, mode))
                    continue
                name, function, reading = measured[(key, mode)]
                with patch.object(module(name), function, return_value=reading) as read:
                    result = pa.adapter(key).limits(mode)
                    read.assert_called_once_with()
                self.assertEqual((result["status"], result["reason"]), ("observed", None), key)
                self.assertTrue(result["windows"])
                with patch.object(module(name), function, return_value=None):
                    result = pa.adapter(key).limits(mode)
                self.assertEqual((result["status"], result["reason"], result["windows"]),
                                 ("unavailable", "native_reading_unavailable", []), key)
            self.assertEqual(pa.adapter(key).limits("interactive")["status"], pa.UNKNOWN)
            with self.assertRaises(pa.InvalidRequest):
                pa.adapter(key).limits("premium")
            with self.assertRaises(pa.InvalidRequest):
                pa.adapter(key).limits("subscription", seat_id="1", connection_generation=1)
        grok = pa.adapter("grok").limits("subscription")
        self.assertEqual((grok["status"], grok["source"]), (pa.UNKNOWN, "external_monitor_required"))


if __name__ == "__main__":
    unittest.main()
