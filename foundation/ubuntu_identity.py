#!/usr/bin/python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Public details for the owner at the Ubuntu console. No SSH login is performed."""
import ipaddress
import json
import os
from pathlib import Path
import pwd
import re
import socket
import subprocess

from lan_tls import CONFIG
from lan_tls_setup import choose_interface


def local_address():
    interfaces = json.loads(subprocess.check_output(
        ["/usr/sbin/ip", "-d", "-j", "-4", "address", "show", "up"], timeout=4))
    routes = json.loads(subprocess.check_output(
        ["/usr/sbin/ip", "-j", "-4", "route", "show", "default"], timeout=4))
    configured = None
    if CONFIG.is_file():
        cfg = json.loads(CONFIG.read_bytes())
        configured = ipaddress.IPv4Interface(f"{cfg['address']}/{cfg['clients'].split('/')[1]}")
    return str(choose_interface(interfaces, routes, configured).ip)


def public_fingerprint(address, port=22, public=Path("/etc/ssh/ssh_host_ed25519_key.pub")):
    # Only the public half on this Ubuntu may authenticate the observed service.
    expected = public.read_bytes().split()[:2]
    if len(expected) != 2 or expected[0] != b"ssh-ed25519":
        raise ValueError("unrecognized public key")
    scan = subprocess.check_output(
        ["/usr/bin/ssh-keyscan", "-4", "-T", "2", "-p", str(port), "-t", "ed25519", address],
        stderr=subprocess.DEVNULL, timeout=4)
    if not any(row.split()[1:] == expected for row in scan.splitlines()):
        raise ValueError("unconfirmed host identity")
    fields = subprocess.check_output(
        ["/usr/bin/ssh-keygen", "-E", "sha256", "-lf", "-"], input=b" ".join(expected)+b"\n",
        stderr=subprocess.DEVNULL, timeout=3).split()
    if len(fields) < 2 or not re.fullmatch(rb"SHA256:[A-Za-z0-9+/]{43}", fields[1]):
        raise ValueError("unexpected fingerprint")
    return fields[1].decode("ascii")


def show():
    host = socket.gethostname()
    if re.fullmatch(r"[a-zA-Z0-9.-]{1,253}", host):
        print(f"Názov Ubuntu servera: {host}")
    login = pwd.getpwuid(os.getuid()).pw_name
    if re.fullmatch(r"[a-z_][a-z0-9_-]{0,30}", login):
        print(f"Prihlásený osobný účet Ubuntu: {login}")
    try:
        address = local_address()
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        print("Súkromná IPv4 sa nedala jednoznačne určiť. Skontroluj sieťové rozhranie Ubuntu.")
        return
    print(f"Súkromná IPv4 servera: {address}")
    try:
        fingerprint = public_fingerprint(address)
    except (OSError, ValueError, subprocess.SubprocessError):
        print("SSH na porte 22 sa nepodarilo overiť. Miestna inštalácia a párovanie cez LAN môžu pokračovať.")
        return
    print(f"Odtlačok servera SSH (ED25519, port 22): {fingerprint}")


if __name__ == "__main__":
    show()
