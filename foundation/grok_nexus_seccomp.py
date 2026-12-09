# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""B1 bot isolation from unix sockets (doplnok 2). Linux x86_64 only, standard library.

A B1 bot runs under the Grok holder's uid. Under that uid a new AF_UNIX socket could reach
/run/mysqld/mysqld.sock (unix_socket authentication: the database would see the holder), the holder's MCP
socket or a manager's bridge socket. The launcher therefore starts every bot through this wrapper:

    python3 -I -B grok_nexus_seccomp.py -- <bot argv>

It loads one seccomp filter into its own process (no new privileges is set first), then execs the bot. The
bot and every descendant (the Grok CLI included) inherit the filter and cannot remove it:

* only the native x86_64 ABI; another architecture or an x32 system call number kills the process;
* socket(AF_UNIX, ...) returns EACCES: no new unix socket, so no connect() to any socket path;
* socketpair() only SOCK_STREAM or SOCK_SEQPACKET (connection-oriented, cannot be reconnected elsewhere);
  a datagram pair, which connect() or sendto() could point at another socket path, returns EACCES;
* io_uring_setup, io_uring_enter and io_uring_register return ENOSYS (an io_uring request could create a
  socket without the socket() system call); libuv and other users fall back to ordinary system calls;
* everything else is allowed: AF_INET and AF_INET6 (Grok reaches xAI; the unit keeps RestrictAddressFamilies),
  inherited pipes and the pipes of socketpair(SOCK_STREAM).
DNS through getaddrinfo keeps working: glibc tries nscd or systemd-resolved over a unix socket, gets EACCES
and falls back to the resolvers in /etc/resolv.conf.
"""
import ctypes
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_launcher_seccomp as base  # noqa: E402  (the same assembler and loader as the launcher's own filter)

NR_SOCKET, NR_SOCKETPAIR = 41, 53
NR_IO_URING = (425, 426, 427)   # io_uring_setup, io_uring_enter, io_uring_register
AF_UNIX = 1
SOCK_STREAM, SOCK_SEQPACKET = 1, 5
SOCK_TYPE_MASK = 0xF
EACCES, ENOSYS = 13, 38
RET_ERRNO = 0x00050000
ALU_AND_K = 0x54


def program():
    """Raw BPF program of the B1 bot filter."""
    a = base._Asm()
    a.ins(base.LD_ABS_W, base.OFF_ARCH)
    a.ins(base.JEQ, base.AUDIT_ARCH_X86_64, None, "kill")
    a.ins(base.LD_ABS_W, base.OFF_NR)
    a.ins(base.JGE, base.X32_BIT, "kill", None)
    a.ins(base.JEQ, NR_SOCKET, "socket", None)
    a.ins(base.JEQ, NR_SOCKETPAIR, "pair", None)
    for nr in NR_IO_URING:
        a.ins(base.JEQ, nr, "uring", None)
    a.ins(base.RET, base.RET_ALLOW)
    a.label("kill")
    a.ins(base.RET, base.RET_KILL)
    a.label("socket")
    a.ins(base.LD_ABS_W, base._arg_low(0))
    a.ins(base.JEQ, AF_UNIX, "deny", None)
    a.ins(base.RET, base.RET_ALLOW)
    a.label("pair")
    a.ins(base.LD_ABS_W, base._arg_low(1))
    a.ins(ALU_AND_K, SOCK_TYPE_MASK)
    a.ins(base.JEQ, SOCK_STREAM, "allow", None)
    a.ins(base.JEQ, SOCK_SEQPACKET, "allow", None)
    a.label("deny")
    a.ins(base.RET, RET_ERRNO | EACCES)
    a.label("allow")
    a.ins(base.RET, base.RET_ALLOW)
    a.label("uring")
    a.ins(base.RET, RET_ERRNO | ENOSYS)
    return a.build()


def install():
    """Load the filter into this process (all threads). Irreversible; children inherit it."""
    if os.uname().machine != "x86_64":
        raise base.SeccompError("seccomp_arch")
    raw = program()
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(base.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise base.SeccompError("seccomp_nnp")
    buf = ctypes.create_string_buffer(raw, len(raw))

    class SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    prog = SockFprog(len(raw) // 8, ctypes.cast(buf, ctypes.c_void_p))
    libc.syscall.restype = ctypes.c_long
    if libc.syscall(ctypes.c_long(base.NR_SECCOMP), ctypes.c_long(base.SECCOMP_SET_MODE_FILTER),
                    ctypes.c_long(base.FILTER_FLAG_TSYNC), ctypes.byref(prog)) != 0:
        raise base.SeccompError("seccomp_load")


def isolated():
    """True when this process cannot create a new AF_UNIX socket (the filter is in force)."""
    import socket
    try:
        socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close()
    except PermissionError:
        return True
    return False


def main(argv):
    if len(argv) < 3 or argv[1] != "--" or not os.path.isabs(argv[2]):
        print("grok_nexus_seccomp_usage", file=sys.stderr)
        return 64
    try:
        install()
    except (base.SeccompError, OSError):
        print("grok_nexus_seccomp_load", file=sys.stderr)
        return 70
    if not isolated():
        print("grok_nexus_seccomp_open", file=sys.stderr)
        return 70
    sys.stderr.flush()
    os.execv(argv[2], argv[2:])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
