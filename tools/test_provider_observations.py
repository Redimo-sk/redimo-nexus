# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Exercise output minimization and missing-data behavior without accounts."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import codex_adapter as cli
import meta_subscription as meta
from provider_observations import collect


class Observations(unittest.TestCase):
    def measure(self, frame):
        rpc = Mock()
        rpc.send.return_value = frame
        with patch.object(cli, "_auth_file", return_value=True), patch.object(cli, "_start_server", return_value=rpc), patch.object(cli, "_close_server") as stop:
            result = collect("codex", "subscription")
        rpc.send.assert_called_once_with("account/rateLimits/read", {}, 2)
        stop.assert_called_once_with(rpc)
        return result

    def test_exact_bucket_only(self):
        frame = {"accountId": "private", "rateLimitUpsell":{"url":"private"},
                 "rateLimits":{"primary":{"usedPercent":1}},
                 "rateLimitsByLimitId":{"codex":{"secondary":{"usedPercent":0, "windowDurationMins":10080}},
                                        "private":{"primary":{"usedPercent":99}}}}
        measured = self.measure(frame)
        self.assertEqual(measured["windows"], [{"window_key":"secondary","used_percent":0,
                                                "window_minutes":10080,"resets_at":None}])
        self.assertNotIn("private", str(measured))
        del frame["rateLimitsByLimitId"]["codex"]
        self.assertEqual(self.measure(frame)["status"], "unavailable")

    def test_invalid_missing_fields(self):
        for value in (True, -1, 101, None, "35"):
            result = self.measure({"rateLimits":{"primary":{"usedPercent":value}}})
            self.assertEqual((result["status"], result["observed_at"], result["windows"]), ("unavailable", None, []))
        window = self.measure({"rateLimits":{"primary":{"usedPercent":100, "resetsAt":False,
                                                         "windowDurationMins":-1}}})["windows"][0]
        self.assertIsNone(window["resets_at"])
        self.assertIsNone(window["window_minutes"])

    def test_unavailable_keeps_errors_private(self):
        with patch.object(cli, "read_subscription_windows", side_effect=ValueError("private")):
            result = collect("codex","subscription")
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("private", str(result))
        with patch.object(cli, "_auth_file",return_value=False), patch.object(cli,"_start_server") as start:
            self.assertEqual(collect("codex","subscription")["status"], "unavailable")
            start.assert_not_called()

    def test_binding_requires_a_seat_and_generation(self):
        args = {"seat_id": 321, "connection_generation": 7}
        outcome = collect("codex", "api", **args)
        self.assertEqual(outcome["binding"], {**args, "provider_key":"codex","mode":"api"})
        for invalid in ({"seat_id":1}, {"seat_id":True,"connection_generation":1},
                        {"seat_id":1,"connection_generation":"not-an-opaque-revision"}):
            with self.assertRaises(ValueError):
                collect("codex","api",**invalid)

    def test_only_known_unbilled_signals(self):
        with patch.object(cli, "read_subscription_windows") as codex, patch.object(meta, "read_subscription_allowance",return_value={"observed_at_ms":123000,"windows":[]}) as allowance:
            for provider in ("codex","meta","claude","qwen","grok","mistral","deepseek","kimi","groq","cerebras"):
                for mode in ("api","subscription"):
                    if mode == "subscription" and provider in ("meta","codex","grok"):continue
                    self.assertEqual(collect(provider,mode)["status"], "unsupported")
            codex.assert_not_called()
            allowance.assert_not_called()
            self.assertEqual(collect("meta","subscription"), {"binding":None,"status":"unavailable","source":"meta_allowance","windows":[],"observed_at":None})
            allowance.assert_not_called()


if __name__ == "__main__":
    unittest.main()
