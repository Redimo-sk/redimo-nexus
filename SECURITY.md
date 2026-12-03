# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use the private
"Report a vulnerability" form of this repository on GitHub (Security → Advisories).
We confirm the report within 3 working days and tell you the next steps.

Include, if you can: the affected version (commit), the component (foundation, PKI tool,
schema, public tree check), how to reproduce it and what an attacker could do.

## Scope

- `foundation/` – the installer, the owner's console, sign-in and pairing, provider
  connections, the local vault.
- `deploy/pki/` – the internal certificate authority tool.
- `db/` – the register schema.
- `tools/` – the public tree check and the release build.

## Rules the code keeps

- No secret ever lives in the repository, in configuration files or in API answers. Keys
  come from the installation's vault at run time (environment or a tmpfs file).
- The Content Security Policy allows scripts only from the console itself.
- `tools/check_public.py` runs in the tests and rejects private addresses, e-mail addresses,
  home paths, tokens, private keys, unreviewed binaries and hidden exceptions.

## Supported versions

Only the latest commit on `main` receives fixes during the pre-1.0 phase.
