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

External contributions (pull requests from people outside the project) are accepted only after
the contributor has signed the REDIMO Nexus Contributor License Agreement (CLA):

- an individual signs `CLA/CLA-individual.md`;
- a company or other organisation signs `CLA/CLA-entity.md` through a person authorised to act
  for it.

To sign, post the comment requested by the CLA bot in your pull request.
When you sign, we store your GitHub account name, the time of signing and the CLA version,
only to prove the licence of your contribution, for as long as the contribution is used.

A pull request from a contributor without a signed CLA is not merged. Feedback and bug reports as
issues are welcome without a CLA.

The project itself remains licensed under AGPL-3.0-only with the additional terms in
`ADDITIONAL-TERMS.md` (version 2; design assets: CC BY 4.0).
