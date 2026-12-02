# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
# Sourced by the login shell. Personal console and installed owner are also
# authenticated independently at both ends of the kernel-credentialed socket.
case "$-" in
    *i*) if [ -z "${SSH_CONNECTION-}${SSH_CLIENT-}${SSH_TTY-}" ] &&
             [ -t 0 ] && [ -t 1 ] && [ -t 2 ] &&
             [ -r /etc/redimo-nexus/lan.json ] &&
             [ -r /opt/redimo-nexus/current/browser_owner.py ]; then
             /usr/bin/python3 -I -B /opt/redimo-nexus/current/browser_owner.py offer || :
         fi ;;
esac
