#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Masking checks using fictitious records and documentation addresses."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import nexus_core
from modules.znalosti.masking import mask_text, safe_code


class MaskingTest(unittest.TestCase):
    def redact(self, text):
        return mask_text(text, nexus_core.mask)

    def test_masks_contacts_network_addresses_and_links(self):
        text = (
            "Kontakt používateľ@example.org, IP 192.0.2.50:443 a ::1.\n"
            "Rozhranie 2001:db8::7, telefón +1 (202) 555-0101.\n"
            "Odkaz https://example.org/help?reference=sample"
        )
        self.assertEqual(
            self.redact(text),
            "Kontakt […], IP […] a […].\nRozhranie […], telefón […].\nOdkaz […]",
        )

    def test_masks_labelled_personal_values_and_keeps_other_lines(self):
        self.assertEqual(
            self.redact('Návod\n"full_name": "Fiktívna Osoba"\nAdresa:\nsyntetický údaj\nZáver'),
            "Návod\n[…]\n[…]\nZáver",
        )

    def test_withholds_text_with_credential_markers(self):
        for text in (
            "Návod\nHeslo = syntetická fráza\nZáver",
            "Authorization: Bearer " + "a" * 12,
            "-----BEGIN " + "PRIVATE KEY-----\nfictitious test material",
            "SHA label " + "AIza" + "A" * 30,
            "Provider material " + "github_pat_" + "x" * 20,
        ):
            with self.subTest(text=text.split()[0]):
                self.assertIsNone(self.redact(text))

    def test_leaves_sample_knowledge_text_readable(self):
        self.assertEqual(
            self.redact("Návod 1.2.3\r\nOverené 2026-11-30T14:00:00.000Z\u202e."),
            "Návod 1.2.3\nOverené 2026-11-30T14:00:00.000Z.",
        )
        for empty in (None, [], 12, "\t\n"):
            self.assertIsNone(self.redact(empty))

    def test_technical_identifiers_keep_only_the_approved_form(self):
        for code in ("guide", "agent-example_2", "x" * 64):
            self.assertEqual(safe_code(code), code)
        for code in (
            None, 1, "", "x" * 65, "Example", "1guide", "agent with spaces", "agent\n",
            "192.0.2.50", "user@example.org", "sk-" + "x" * 20,
        ):
            self.assertIsNone(safe_code(code))


if __name__ == "__main__":
    unittest.main()
