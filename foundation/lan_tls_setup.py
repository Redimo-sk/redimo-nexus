#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Root-console configuration and live fingerprint for the native LAN entry."""
import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile

import lan_tls as lan


def write_public(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        stage = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), 0o644)
            os.replace(stage, path)
        finally:
            stage.unlink(missing_ok=True)


def choose_interface(interfaces, routes, requested):
    """Select an explicitly named address or a single physical default interface."""
    default_devices = {route.get("dev") for route in routes if route.get("dst") == "default"}
    candidates = []
    for interface in interfaces:
        name = interface["ifname"]
        if requested is None and (name not in default_devices or "linkinfo" in interface
                                  or not Path("/sys/class/net", name, "device").exists()):
            continue
        for address in interface.get("addr_info", []):
            if address.get("family") != "inet" or address.get("scope") != "global":
                continue
            value = ipaddress.IPv4Interface(f"{address['local']}/{address['prefixlen']}")
            try:
                lan.address_scope(str(value.ip), str(value.network))
            except ValueError:
                continue
            if requested is None or value.ip == requested.ip and requested.network.subnet_of(value.network):
                candidates.append(requested or value)
    if len(candidates) != 1:
        raise ValueError("Vyber lokálnu adresu servera a jej podsieť parametrom --lan=ADRESA/PREFIX.")
    return candidates[0]


def install_defaults(args):
    if lan.CONFIG.exists():
        if args.interface:
            current = json.loads(lan.CONFIG.read_bytes())
            subnet = ipaddress.IPv4Interface(args.interface)
            if (str(subnet.ip), str(subnet.network)) != (current.get("address"), current.get("clients")):
                raise ValueError("Existujúce nastavenie LAN upraví správca príkazom configure.")
        return
    interfaces = json.loads(subprocess.check_output(["ip", "-d", "-j", "-4", "address", "show", "up"]))
    routes = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "show", "default"]))
    requested = ipaddress.IPv4Interface(args.interface) if args.interface else None
    address = choose_interface(interfaces, routes, requested)
    configure(argparse.Namespace(address=str(address.ip), clients=str(address.network),
                                 cert=None, key_ref=None, hostname=None))


def configure(args):
    ip, clients = lan.address_scope(args.address, args.clients)
    addresses = json.loads(subprocess.check_output(["ip", "-j", "-4", "address", "show", "up"]))
    connected = [ipaddress.ip_interface(item["local"] + "/" + str(item["prefixlen"]))
                 for iface in addresses for item in iface["addr_info"] if item["family"] == "inet"]
    if not any(item.ip == ip and clients.subnet_of(item.network) for item in connected):
        raise ValueError("Vyber pridelenú IPv4 a schválený podsieťový rozsah tejto sieťovej karty.")
    config = {"address":str(ip), "clients":str(clients), "mode":"temporary"}
    pin=getattr(args,"systemd_tls_leaf_sha256",None)
    if pin is not None:
        if (not re.fullmatch(r"[a-f0-9]{64}",pin) or args.hostname or getattr(args,"terminal_host",None)
                or args.cert or args.key_ref):
            raise ValueError("Pre TLS údaje služby zadaj IP vstup a schválený SHA-256 listového certifikátu.")
        config.update(mode="systemd",terminal_on_own_port=True,leaf_sha256=pin)
        write_public(lan.CONFIG,(json.dumps(config,sort_keys=True)+"\n").encode())
        print("Uložené. Pred štartom služby priprav schválený certifikát a kľúč pre LoadCredential.")
        return
    if args.hostname:
        config["hostname"] = lan.hostname(args.hostname)
    alternate=getattr(args,"terminal_host",None)
    if getattr(args, "terminal_on_own_port", False):
        if args.hostname or alternate or not args.cert or not args.key_ref:
            raise ValueError("Samostatný port terminálu vyžaduje prístup cez IP, certifikát a odkaz na kľúč.")
        config["terminal_on_own_port"] = True
    if alternate:
        if not args.cert or alternate==lan.public_identity(config):
            raise ValueError("Terminál vyžaduje odlišné meno alebo IP toho istého servera a dôveryhodný certifikát.")
        config["terminal_host"]=str(ip) if alternate==str(ip) else lan.hostname(alternate)
    if bool(args.cert) != bool(args.key_ref):
        raise ValueError("Zadaj verejný reťazec aj odkaz na kľúč v trezore.")
    if args.cert:
        import local_vault
        ref = args.key_ref.split(":")
        if (len(ref) != 6 or ref[2:5] != ["nexus-console", "tls", "server"]
                or local_vault.reference(*ref[1:]) != args.key_ref):
            raise ValueError("Neplatný odkaz na TLS kľúč v trezore.")
        pem = args.cert.read_bytes()
        # Reject mixed PEMs before copying anything to disk.
        if len(pem) > 131072 or not re.fullmatch(rb"(?:\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*)+", pem):
            raise ValueError("Zadaj iba verejný PEM reťazec certifikátov.")
        lan.fingerprint(pem)
        if (alternate or config.get("terminal_on_own_port")) and not lan.terminal_identity(dict(config,mode="vault"),args.cert):
            raise ValueError("Over adresu terminálu v SAN certifikátu a pri použití mena aj jeho DNS.")
        # A content-addressed public chain keeps reconfiguration atomic.
        name = "lan-" + hashlib.sha256(pem).hexdigest() + ".pem"
        write_public(lan.CONFIG.with_name(name), pem)
        config.update(mode="vault", key_ref=args.key_ref, chain=name)
    write_public(lan.CONFIG,(json.dumps(config,sort_keys=True)+"\n").encode())
    print("Konfigurácia uložená. Po reštarte služby redimo-nexus over stav príkazom status.")


def status():
    config = json.loads(lan.CONFIG.read_bytes())
    address, _ = lan.address_scope(config["address"], config["clients"])
    receipt = json.loads((lan.RUN / "public.json").read_bytes())
    name = lan.public_identity(config)
    # Send the public status probe only after the OS-protected pin matches.
    probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    probe.check_hostname = False
    probe.verify_mode = ssl.CERT_NONE
    probe.minimum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection((str(address), lan.PORT), timeout=3) as sock:
        with probe.wrap_socket(sock, server_hostname=name) as peer:
            digest = hashlib.sha256(peer.getpeercert(binary_form=True)).hexdigest()
            url = f"https://{name}:{lan.PORT}/"
            if receipt != {"address":str(address),"url":url,"sha256":digest}:
                raise ValueError("Stav nesúhlasí so skutočným certifikátom.")
            peer.sendall(f"GET /browser/status HTTP/1.1\r\nHost: {name}:{lan.PORT}\r\nConnection: close\r\n\r\n".encode("ascii"))
            response = http.client.HTTPResponse(peer)
            response.begin()
            expected = lan.lan_vpn_peer.read_peer(lan.lan_vpn_peer.POLICY)
            if response.getheader("X-Nexus-VPN") != lan.lan_vpn_peer.proof(expected):
                raise ValueError("Aktívny HTTPS vstup nezodpovedá schválenej VPN politike.")
            capability = json.loads(response.read(1024))
            if (response.status != 200 or not isinstance(capability, dict)
                    or capability.get("available") is not True or capability.get("transport") != "https"):
                raise ValueError("Párovanie prehliadača ešte nie je dostupné.")
    if config["mode"] == "temporary":
        print("Spojovací údaj pre Open-Nexus na notebooku:")
        print(f"https://{address}:{lan.PORT}/#sha256={digest}")
    else:
        print("Otvor Nexus v prehliadači:")
        print(url)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    setup = sub.add_parser("configure")
    setup.add_argument("address")
    setup.add_argument("clients", help="Approved local IPv4 subnet (CIDR)")
    setup.add_argument("--hostname")
    setup.add_argument("--terminal-host", help="Distinct terminal DNS name or the same server IPv4, covered by the certificate")
    setup.add_argument("--terminal-on-own-port", action="store_true",
                       help="Use the same certified console IP for the separate HTTPS terminal port")
    setup.add_argument("--systemd-tls-leaf-sha256",metavar="HEX",
                       help="Overený odtlačok certifikátu pre HTTPS konzolu a samostatný port terminálu cez systemd")
    setup.add_argument("--cert", type=Path, help="Public PEM chain")
    setup.add_argument("--key-ref", help="OpenBao reference for nexus-console:tls:server")
    defaults = sub.add_parser("install-defaults")
    defaults.add_argument("--interface", help="IPv4/prefix")
    peer = sub.add_parser("vpn-peer", help="Approve one source /32 on an existing native WireGuard interface")
    peer.add_argument("interface")
    peer.add_argument("client")
    sub.add_parser("clear-vpn-peer", help="Remove the additional HTTPS client policy")
    sub.add_parser("status")
    args = parser.parse_args()
    if os.getuid() != 0:
        parser.error("Spusti z dôveryhodnej konzoly správcu.")
    if args.action == "status":
        status()
    elif args.action == "vpn-peer":
        config = {"interface": args.interface, "client": args.client}
        lan.lan_vpn_peer.resolve(config)
        write_public(lan.lan_vpn_peer.POLICY, (json.dumps(config) + "\n").encode("ascii"))
        print("Po schválenom reštarte redimo-nexus over HTTPS cez VPN aj z pôvodnej LAN.")
    elif args.action == "clear-vpn-peer":
        lan.lan_vpn_peer.POLICY.unlink(missing_ok=True)
        print("Po schválenom reštarte redimo-nexus over, že doplnkový prístup je zatvorený.")
    elif args.action == "install-defaults":
        install_defaults(args)
    else:
        configure(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as err:
        if isinstance(err, ValueError):
            sys.exit("Skontroluj IPv4, podsieť a stav HTTPS. Pri viacerých kartách použi --lan=ADRESA/PREFIX.")
        sys.exit("Over konfiguráciu LAN, trezor a bežiacu službu. " + type(err).__name__)
