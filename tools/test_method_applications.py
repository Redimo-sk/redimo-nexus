# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Verify that personal and manager applications remain independently selectable."""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import l0_catalog as catalog
from onboarding import Onboarding
from owner_setup import provider_states


class MethodApplications(unittest.TestCase):
    def setUp(self):
        self.store = MagicMock()
        self.cur = self.store.cursor.return_value.__enter__.return_value
        self.service = Onboarding(self.store)
        self.enterContext(patch("onboarding.require_active_owner"))
        self.enterContext(patch.object(catalog.provider_prepare, "status", return_value="available"))

    def slot(self, name):
        self.cur.fetchall.return_value = [{"provider_key": name, "subscription_mode": 0}]
        return catalog.catalogue(self.cur, name)[0]

    def test_partial_release_and_personal_only(self):
        with patch.dict(catalog.API_APPS, {}, clear=True), patch.object(catalog.groq_native, "installed", return_value=True):
            slot = self.slot("groq")
            self.assertEqual(slot["modes"], [])
            self.assertFalse(any(m["id"] == "groq_mcp_api" for m in slot["access"]["methods"]))
        app = MagicMock()
        app.available.return_value = False
        with patch.dict(catalog.API_APPS, {"groq": app}, clear=True), patch.object(catalog.groq_native, "installed", return_value=True):
            slot = self.slot("groq")
            methods = {m["id"]: m for m in slot["access"]["methods"]}
            self.assertTrue(methods["groq_reference_tui"]["app_installed"])
            self.assertFalse(methods["groq_mcp_api"]["app_installed"])
            self.assertFalse(self.service.ready("groq", "api", "groq_mcp_api"))
            self.assertNotEqual(provider_states([slot])["groq"], "ready")
            self.assertNotIn("mistral_agents_api", [m["id"] for m in self.slot("mistral")["access"]["methods"]])

    def test_missing_host_prerequisite_disables_groq_chat(self):
        with patch.object(catalog.provider_prepare, "packaged", return_value=True), patch.object(
            catalog.provider_prepare.os, "access", side_effect=lambda path, _: path != "/usr/bin/ld"
        ):
            self.assertFalse(catalog.provider_prepare._supported("groq-chat"))
            self.assertTrue(catalog.provider_prepare._supported("mistral-chat"))

    def test_prepare_target_and_explicit_consent(self):
        for name, personal_id, chat_id in (("groq", "groq_reference_tui", "groq_mcp_api"),
                                         ("mistral", "mistral_account", "mistral_agents_api")):
            app = MagicMock()
            app.available.return_value = False
            personal = catalog.groq_native if name == "groq" else catalog.mistral_native
            with patch.dict(catalog.API_APPS, {name: app}), patch.object(personal, "installed", return_value=False), \
                    patch.object(catalog.provider_prepare, "request_install", return_value="pending") as install:
                self.slot(name)
                base = dict(action="prepare", provider=name, install_consent=True)
                if name == "groq":
                    with self.assertRaisesRegex(ValueError, "unsupported_method_preparation"):
                        self.service.invoke(dict(base, access_method="groqcloud_info"))
                for rid in (name + "-chat", {"id": chat_id}, "unknown_method"):
                    with self.assertRaises(ValueError):
                        self.service.invoke(dict(base, access_method=rid))
                with self.assertRaises(ValueError):
                    self.service.invoke(dict(base, access_method=chat_id, install_consent=1))
                install.assert_not_called()
                response = self.service.invoke(dict(base, access_method=chat_id))
                install.assert_called_once_with(name + "-chat")
                self.assertEqual(next(m for m in response["access"]["methods"] if m["id"] == chat_id)["prepare_state"], "pending")
                self.service.invoke(dict(base, access_method=personal_id))
                self.service.invoke(base)
                self.assertEqual([c.args[0] for c in install.call_args_list], [name + "-chat", name, name])
                app.available.return_value = True
                app.ready.return_value = True
                slot = self.slot(name)
                self.assertEqual(slot["modes"], ["api"])
                self.assertEqual(slot["application"], catalog.METHOD_APPS[chat_id][3])
                self.assertTrue(self.service.invoke(dict(provider=name, action="status", mode="api", access_method=chat_id))["ready"])
                self.assertEqual(provider_states([slot])[name], "ready")


if __name__ == "__main__":
    unittest.main()
