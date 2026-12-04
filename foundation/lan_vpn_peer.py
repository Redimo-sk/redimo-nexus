# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Explicitly authorized WireGuard sources on a native IPv4 HTTPS listening socket."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess

POLICY = Path("/etc/redimo-nexus/vpn-peer.json")
SHARED = ipaddress.IPv4Network("100.64.0.0/10")  # check-public: allow private-ip (published RFC 6598 network definition)
MAX_CLIENTS = 32


def read_peer(path):
    def trusted(info, kind):
        if not kind(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("untrusted VPN policy")
    with_dir = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=with_dir)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as stream:
            trusted(os.fstat(with_dir), stat.S_ISDIR)
            trusted(os.fstat(stream.fileno()), stat.S_ISREG)
            raw = stream.read(1025)
            if len(raw) > 1024:
                raise ValueError("oversized VPN policy")
            config = json.loads(raw)
    finally:
        os.close(with_dir)
    return resolve(config)


def clients(config):
    """The authorized sources: "clients" (a list of /32) or the older single "client".

    Any other shape, a wider prefix or an address outside the shared range is refused,
    so the VPN listener does not start (fail-closed) while the LAN stays available."""
    if not isinstance(config, dict) or set(config) not in ({"client", "interface"}, {"clients", "interface"}):
        raise ValueError("invalid VPN policy")
    listed = config["clients"] if "clients" in config else [config["client"]]
    if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_CLIENTS:
        raise ValueError("invalid VPN policy")
    found = []
    for value in listed:
        if not isinstance(value, str):
            raise ValueError("invalid VPN policy")
        network = ipaddress.IPv4Network(value)
        if str(network) != value or network.prefixlen != 32 or not network.subnet_of(SHARED):
            raise ValueError("a single shared-address client is required")
        found.append(network.network_address)
    if len(set(found)) != len(found):
        raise ValueError("duplicate VPN client")
    return tuple(sorted(found))


def wireguard_index(name):
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", name):
        raise ValueError("invalid WireGuard interface")
    result = subprocess.run(["/usr/sbin/ip", "-j", "-d", "link", "show", "dev", name], check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
    link, = json.loads(result.stdout)
    index = socket.if_nametoindex(name)
    if link["ifindex"] != index or link.get("linkinfo", {}).get("info_kind") != "wireguard":
        raise ValueError("a native WireGuard interface is required")
    return index


def resolve(config):
    """(authorized source addresses, interface index); the same policy for the VPN console and terminal."""
    return clients(config), wireguard_index(config["interface"])


def bind_device(sock, ifindex):
    # On Linux the first device binding of a fresh socket requires no capability.
    # Linux holds the numeric interface binding through bind/listen/accept.
    name = socket.if_indextoname(ifindex)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, name.encode("ascii") + b"\0")
    bound = sock.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 16).rstrip(b"\0")
    if bound != name.encode("ascii") or socket.if_nametoindex(name) != ifindex:
        raise ValueError("VPN listener device changed")


def proof(peer):
    if peer is None:
        return None
    addresses, ifindex = peer
    # One client keeps the proof of the older single-client policy.
    return hashlib.sha256(f"{','.join(map(str, addresses))}/{ifindex}".encode("ascii")).hexdigest()


def active_proof(sock, peer):
    try:
        if sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
            bound = sock.getsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, 16).rstrip(b"\0")
            if bound and socket.if_nametoindex(bound.decode("ascii")) == peer[1]:
                return proof(peer)
    except (OSError, ValueError):
        pass
    return None
