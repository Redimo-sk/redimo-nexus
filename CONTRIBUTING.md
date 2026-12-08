# Contributing to REDIMO Nexus

Thank you for helping. A few rules keep the project safe to publish and easy to maintain.

## Language

- Code, comments, commit messages and identifiers: English.
- Documentation: Slovak and English (`docs/sk/…` and `docs/…`).
- User interface: Slovak (default), Czech and English. Every text lives in the catalogues
  `console/i18n/{sk,cs,en}.json`; no text is written directly in JavaScript or HTML.
  The tests fail when a key is missing in one language.

## Before you open a pull request

1. Run `tools/run_tests.sh`. It runs the unit tests, the catalogue and accessibility checks
   and `tools/check_public.py`.
   After a partial change, run only the tests of the touched parts and their direct dependencies:
   `tools/select_tests.py --base <last revision with approved tests> --record <file>` lists them and
   records the reason. Approved parts the change does not touch keep their evidence. The full run is
   needed only when the shared core in `tools/test-map.json` changes, or with `--full --reason`.
   A file no test covers stops the selection (exit 3): extend the map or give the reason.
2. Use only synthetic data in tests: addresses from 192.0.2.0/24, 198.51.100.0/24,
   203.0.113.0/24 or 2001:db8::/32, domains example.org, example.com, example.net or `*.test`,
   invented names.
3. Never commit a password, key, token, private address, host name, personal name, e-mail
   address or internal path of a real installation. Installations keep such data in their
   own private repository that pins a version of this one.
4. Add the SPDX header to new source files:

       SPDX-License-Identifier: AGPL-3.0-only
       Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO
       Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md

   (or your own copyright line next to it for substantial new work).

## Design

The console uses the REDIMO theme (`console/static/theme/redimo/`), a pinned package taken
from the production design manual with a sha256 manifest. Do not edit pinned files by hand;
re-pin them with `tools/pin_design.py`. New components follow the existing tokens. Every
screen must meet WCAG 2.1 AA in the light, dark and high-contrast theme and work on a 360 px
wide phone.

## Licence of contributions

By contributing you agree that your contribution is licensed under AGPL-3.0-only with the
additional terms in `ADDITIONAL-TERMS.md` (design assets: CC BY 4.0).
