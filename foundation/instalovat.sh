#!/bin/sh
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
set -eu
cd -P -- "$(dirname -- "$0")"
if [ "$(/usr/bin/id -u)" -eq 0 ] || [ ! -t 0 ] || [ ! -t 1 ] || [ ! -t 2 ]; then
    echo "Spusti bash instalovat.sh ako osobný používateľ v miestnej konzole Ubuntu." >&2
    exit 2
fi
# Check the actual console session before proposing sudo. Never issue a code as root.
/usr/bin/python3 -I -B -c '
import os,runpy,sys
check=runpy.run_path("browser_owner.py")["local_owner_terminal"]
sys.exit(0 if check(os.getpid(),os.getuid()) else "Použi miestnu osobnú konzolu Ubuntu.")
'
if [ "${1:-}" = --identita-servera ]; then
    [ "$#" -eq 1 ] || exit 2
    exec /usr/bin/python3 -EsB ./ubuntu_identity.py >/dev/tty
fi
sha256sum --strict -c SHA256SUMS >/dev/null
/usr/bin/python3 -IB ./ubuntu_cpu.py
# The owner enters their standard Ubuntu password in sudo's own terminal prompt.
/usr/bin/sudo /usr/bin/bash ./setup-ubuntu.sh "$@"
for option do
    case "$option" in --check|--help|-h) exit 0 ;; esac
done
/usr/bin/python3 -EsB /opt/redimo-nexus/current/ubuntu_identity.py >/dev/tty
for option do
    case "$option" in --local-only) exit 0 ;; esac
done
exec /usr/bin/python3 -I -B /opt/redimo-nexus/current/browser_owner.py offer
