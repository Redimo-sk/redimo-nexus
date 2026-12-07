# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Kernel limit on identity changes of the bridge launcher. Linux x86_64 only, standard library.

The launcher keeps CAP_SETUID and CAP_SETGID. Without a further limit that equals root, because
setuid(0) would give ownership of every root file. install() loads one seccomp filter into the
calling process before it reads any input; every child inherits it and cannot remove it:

* only the native x86_64 ABI; another architecture or an x32 system call number kills the process;
* setuid, setreuid, setresuid, setfsuid accept only the listed UIDs, the reserved range or -1;
* setgid, setregid, setresgid, setfsgid accept only the listed GIDs, the reserved range or -1;
* setgroups accepts only an empty list (children run without supplementary groups);
* every other identity value, including 0, returns EPERM.
The kernel truncates uid_t, gid_t and the setgroups size to 32 bits; the filter checks the same bits.
"""
import ctypes
import os
import struct

AUDIT_ARCH_X86_64 = 0xC000003E
X32_BIT = 0x40000000
UNCHANGED = 0xFFFFFFFF
RET_ALLOW = 0x7FFF0000
RET_EPERM = 0x00050000 | 1
RET_KILL = 0x80000000
LD_ABS_W, JEQ, JGE, JGT, RET = 0x20, 0x15, 0x35, 0x25, 0x06
NR_SECCOMP = 317
PR_SET_NO_NEW_PRIVS = 38
SECCOMP_SET_MODE_FILTER, FILTER_FLAG_TSYNC = 1, 1
OFF_NR, OFF_ARCH = 0, 4
# x86_64 system call numbers and how many identity arguments each one carries.
UID_CALLS = {105: 1, 113: 2, 117: 3, 122: 1}   # setuid, setreuid, setresuid, setfsuid
GID_CALLS = {106: 1, 114: 2, 119: 3, 123: 1}   # setgid, setregid, setresgid, setfsgid
SETGROUPS = 116


class SeccompError(Exception):
    pass


def _arg_low(i):
    return 16 + 8 * i  # little endian: low 32 bits of args[i] in struct seccomp_data


class _Asm:
    """Forward-only assembler; jump targets are labels resolved in build()."""
    def __init__(self):
        self.code, self.labels = [], {}

    def label(self, name):
        if name in self.labels:
            raise SeccompError("seccomp_label")
        self.labels[name] = len(self.code)

    def ins(self, op, k, jt=None, jf=None):
        self.code.append((op, jt, jf, k))

    def build(self):
        out = []
        for pc, (op, jt, jf, k) in enumerate(self.code):
            def rel(target):
                if target is None:
                    return 0
                off = self.labels[target] - pc - 1
                if not 0 <= off <= 255:
                    raise SeccompError("seccomp_jump")
                return off
            out.append(struct.pack("=HBBI", op, rel(jt), rel(jf), k & 0xFFFFFFFF))
        if len(out) > 4096:
            raise SeccompError("seccomp_size")
        return b"".join(out)


def _check_ids(asm, tag, count, exact, ranges):
    """Every argument must be -1, one of exact or inside one inclusive range; otherwise EPERM."""
    for i in range(count):
        ok = f"{tag}_ok{i}"
        asm.ins(LD_ABS_W, _arg_low(i))
        asm.ins(JEQ, UNCHANGED, ok, None)
        for value in sorted(exact):
            asm.ins(JEQ, value, ok, None)
        for n, (lo, hi) in enumerate(ranges):
            nxt = f"{tag}_r{i}_{n}"
            asm.ins(JGE, lo, None, nxt)       # A >= lo ? check the upper bound : next range
            asm.ins(JGT, hi, nxt, ok)         # A > hi ? next range : allowed
            asm.label(nxt)
        asm.ins(RET, RET_EPERM)
        asm.label(ok)
    asm.ins(RET, RET_ALLOW)


def program(uids, gids, uid_ranges=(), gid_ranges=()):
    """Raw BPF program. Identities never include 0; ranges are inclusive (lo, hi) with lo >= 1."""
    for v in list(uids) + list(gids):
        if type(v) is not int or not 0 < v < UNCHANGED:
            raise SeccompError("seccomp_id")
    for lo, hi in list(uid_ranges) + list(gid_ranges):
        if type(lo) is not int or type(hi) is not int or not 0 < lo <= hi < UNCHANGED:
            raise SeccompError("seccomp_range")
    a = _Asm()
    a.ins(LD_ABS_W, OFF_ARCH)
    a.ins(JEQ, AUDIT_ARCH_X86_64, None, "kill")
    a.ins(LD_ABS_W, OFF_NR)
    a.ins(JGE, X32_BIT, "kill", None)
    for nr in UID_CALLS:
        a.ins(JEQ, nr, f"u{nr}", None)
    for nr in GID_CALLS:
        a.ins(JEQ, nr, f"g{nr}", None)
    a.ins(JEQ, SETGROUPS, "groups", None)
    a.ins(RET, RET_ALLOW)
    a.label("kill")
    a.ins(RET, RET_KILL)
    a.label("groups")
    a.ins(LD_ABS_W, _arg_low(0))
    a.ins(JEQ, 0, None, "groups_deny")
    a.ins(RET, RET_ALLOW)
    a.label("groups_deny")
    a.ins(RET, RET_EPERM)
    for nr, count in UID_CALLS.items():
        a.label(f"u{nr}")
        _check_ids(a, f"u{nr}", count, set(uids), list(uid_ranges))
    for nr, count in GID_CALLS.items():
        a.label(f"g{nr}")
        _check_ids(a, f"g{nr}", count, set(gids), list(gid_ranges))
    return a.build()


def install(uids, gids, uid_ranges=(), gid_ranges=()):
    """Load the filter into this process (all threads). Irreversible; children inherit it."""
    if os.uname().machine != "x86_64":
        raise SeccompError("seccomp_arch")
    raw = program(uids, gids, uid_ranges, gid_ranges)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise SeccompError("seccomp_nnp")
    buf = ctypes.create_string_buffer(raw, len(raw))

    class SockFprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    prog = SockFprog(len(raw) // 8, ctypes.cast(buf, ctypes.c_void_p))
    libc.syscall.restype = ctypes.c_long
    if libc.syscall(ctypes.c_long(NR_SECCOMP), ctypes.c_long(SECCOMP_SET_MODE_FILTER),
                    ctypes.c_long(FILTER_FLAG_TSYNC), ctypes.byref(prog)) != 0:
        raise SeccompError("seccomp_load")