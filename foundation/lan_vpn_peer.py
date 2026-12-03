# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One explicitly authorized WireGuard source on a native IPv4 HTTPS listening socket."""
import ctypes
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import socket
import stat
import subprocess

POLICY = Path("/etc/redimo-nexus/vpn-peer.json")
SHARED = ipaddress.IPv4Network("100.64.0.0/10")  # check-public: allow private-ip (published RFC 6598 network definition)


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


def resolve(config):
    if not isinstance(config, dict) or set(config) != {"client", "interface"}:
        raise ValueError("invalid VPN policy")
    network = ipaddress.IPv4Network(config["client"])
    name = config["interface"]
    if str(network) != config["client"] or network.prefixlen != 32 or not network.subnet_of(SHARED):
        raise ValueError("a single shared-address client is required")
    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,14}", name):
        raise ValueError("invalid WireGuard interface")
    result = subprocess.run(["/usr/sbin/ip", "-j", "-d", "link", "show", "dev", name], check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
    link, = json.loads(result.stdout)
    index = socket.if_nametoindex(name)
    if link["ifindex"] != index or link.get("linkinfo", {}).get("info_kind") != "wireguard":
        raise ValueError("a native WireGuard interface is required")
    return network.network_address, index


def bind_peer(sock, client, ifindex):
    # Classic Linux socket BPF, UAPI linux/{filter,if_ether}.h. Match actual skb
    # input interface and the network-header IPv4 source on SYN and subsequent data.
    class Instruction(ctypes.Structure):
        _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
                    ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint32)]

    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Instruction))]

    load_abs, jump_equal, ret = 0x20, 0x15, 0x06
    input_interface = (-4096 + 8) & 0xffffffff  # SKF_AD_OFF + SKF_AD_IFINDEX
    source_address = (-0x100000 + 12) & 0xffffffff  # SKF_NET_OFF + offsetof(iphdr, saddr)
    code = (Instruction * 8)(
        Instruction(load_abs, 0, 0, input_interface),
        Instruction(jump_equal, 0, 2, ifindex),
        Instruction(load_abs, 0, 0, source_address),
        Instruction(jump_equal, 2, 3, int(client)),
        Instruction(load_abs, 0, 0, source_address),
        Instruction(jump_equal, 1, 0, int(client)),
        Instruction(ret, 0, 0, 0xffffffff),
        Instruction(ret, 0, 0, 0),
    )
    sock.setsockopt(socket.SOL_SOCKET, 26, bytes(Program(len(code), code)))  # SO_ATTACH_FILTER
    sock.setsockopt(socket.SOL_SOCKET, 44, 1)  # SO_LOCK_FILTER


def install(sock):
    try:
        peer = read_peer(POLICY)
        if peer is not None:
            client, index = peer
            bind_peer(sock, client, index)
            return client
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        logging.error("Nexus HTTPS VPN peer unavailable. Verify root policy and WireGuard interface.")
    return None
