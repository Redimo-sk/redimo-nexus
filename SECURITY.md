# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use the private
"Report a vulnerability" form of this repository on GitHub (Security → Advisories).
We confirm the report within 3 working days and tell you the next steps.

Include, if you can: the affected version (commit), the component (core, console, PKI tool,
schema), how to reproduce it and what an attacker could do.

## Scope

- `core/` – the read-only Core API (`/api/v1/`), token checks, audit log.
- `console/` – the web console, sign-in (OpenID Connect with PKCE), session handling,
  the module interface.
- `deploy/pki/` – the internal certificate authority tool.
- `db/` – the register schema.

## Rules the code keeps

- No secret ever lives in the repository, in configuration files or in API answers. Keys
  come from the installation's vault at run time (environment or a tmpfs file).
- The Core API and the console accept only GET in milestone M1 (sign-in and sign-out are the
  only other console routes).
- Every page is built with `textContent`; the Content Security Policy allows scripts only
  from the console itself.
- `tools/check_public.py` runs in the tests and rejects private addresses, e-mail addresses,
  home paths, tokens and private keys.

## Supported versions

Only the latest commit on `main` receives fixes during the pre-1.0 phase.
