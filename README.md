# Integrator PROOF checks

Run from .230 against any release commit; they read blobs with git show and write nothing.

- proof/check_manager_pins.py <git-dir> <commit>: every MANAGER_FILES pin in foundation/terminal_access.py must equal the sha256 of the shipped file (2001396, qms 643). Required in every PROOF since R6f5.
