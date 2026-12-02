# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Open the owner console using an already authorised OpenSSH host."""
import argparse
import re
import socket
import subprocess
import sys
import webbrowser

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("host", nargs="?", help="SSH alias or user@hostname")
    args = parser.parse_args()
    host = args.host or input("SSH účet a adresa servera: ").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_@.:-]*", host):
        sys.exit("Skontroluj SSH alias alebo používateľ@server.")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        port = probe.getsockname()[1]
    command = ["ssh","-T","-o","StrictHostKeyChecking=yes","-o","ExitOnForwardFailure=yes",
               "-o","ServerAliveInterval=20","-L",f"127.0.0.1:{port}:127.0.0.1:18745",
               host,"/usr/local/bin/redimo-nexus-connect"]
    tunnel = subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    try:
        ticket = tunnel.stdout.readline().strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",ticket):
            sys.exit("Server nevydal jednorazový prístup. Over SSH účet, členstvo vlastníka a stav služby.")
        if not webbrowser.open(f"http://127.0.0.1:{port}/#ticket={ticket}"):
            sys.exit("Predvolený prehliadač sa nepodarilo otvoriť.")
        print("Nexus je otvorený v prehliadači. Enter ukončí tunel.")
        input()
    finally:
        tunnel.stdin.close()
        if tunnel.poll() is None:
            tunnel.terminate()
        tunnel.wait()
if __name__=="__main__":
    main()

