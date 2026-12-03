# REDIMO Nexus

*Slovensky: [README.sk.md](README.sk.md)*

REDIMO Nexus is the control plane of a small company that works with many AI agents: one
register of people, agents, seats, subscriptions, devices, projects and skills, one read-only
Core API over it, and one web console where the owner sees limits, payments, devices and
projects within three clicks, on a computer and on a phone.

**First installation on Ubuntu.** Extract the installer ZIP and open **START.html**.
Choose a dedicated computer or a virtual server. The guide covers browser pairing and
selecting your first manager. Nexus has no licence fee. Each provider sets its own
subscription and API charges.

The application in `foundation/` provides the installer, the first conversation, personal
approvals, supported provider connections and the console. `db/` holds the register schema.

## Parts

| Folder | What it is |
|---|---|
| `console/static/theme/` | Themes. `redimo` is the REDIMO design manual as a pinned package with a sha256 manifest; `neutral` has no marks. |
| `db/` | MariaDB schema of the register (`migrations/`), reference data and the schema test. |
| `deploy/pki/` | `nexus_pki.py`, a small internal CA for the TLS listeners; keys go only to a vault. |
| `tools/` | `check_public.py` (no private data in the tree), `pin_design.py`, `run_tests.sh`. |
| `foundation/` | Standalone Ubuntu installer and first conversation. With Python 3 and `markdown-it-py==4.0.0` in the build environment, build a verified ZIP from a commit with `python3 tools/build_foundation.py nexus.zip --revision HEAD --deny-file DENY --pin PIN` (the private deny list and the release pin of the publisher). Open `START.html` in the extracted ZIP. [Guide source](foundation/START.md). |
| `docs/` | Documentation in English, `docs/sk/` in Slovak. |

## How an installation uses it

An installation keeps its own data (configuration, host names, import of its old tables,
certificates) in a private repository that pins one commit of this repository. Its installer
unpacks the pinned public tree, lays the private files over it (no file may be overwritten)
and starts the services. Nothing private is ever committed here.

## Run the tests

    tools/run_tests.sh            # check_public and its tests, design package, attribution
    db/tests/run_schema_test.sh   # schema test in a throwaway MariaDB container (Docker)

## Licence

- Code: GNU AGPL v3 only (`LICENSE`) with the additional terms in `ADDITIONAL-TERMS.md`:
  the user interface must show "Powered by REDIMO Nexus – Ing. Mgr. Milan Pleško – REDIMO – Redimo.sk",
  also when you run it as an online service.
- Style sheets and scripts of the REDIMO theme are code (AGPL-3.0-only). Graphics and the
  design manual: CC BY 4.0. Fonts: SIL OFL 1.1. Every file's licence: SPDX header or `REUSE.toml`.
- Names and logos: see `TRADEMARKS.md`.

Copyright (C) 2026 Ing. Mgr. Milan Pleško – REDIMO. Security reports: `SECURITY.md`.
Contributions: `CONTRIBUTING.md`.
