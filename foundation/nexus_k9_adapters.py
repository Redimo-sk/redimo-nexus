# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Reconcile K9 executables with one approved release on Linux.

The upgrade controller supplies the pinned SHA256SUMS digest, a physical release
directory and the approved suspension list. It owns the update lock, journal,
quiescing of workers, method selection and recovery. No provider is contacted.
Reconcile the previous release on every rollback before starting its services.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat


TARGET = Path("/etc/redimo-nexus/k9-adapters")
_PREFIX = "k9-adapter-"
_METHOD = re.compile(r"[a-z0-9][a-z0-9_]{0,80}_vault_api")
_LINE = re.compile(rb"([0-9a-f]{64})  ([a-zA-Z0-9_-][a-zA-Z0-9._-]*)\n")
_DIR = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
_LIMIT = 32 * 1024 * 1024


class AdapterError(RuntimeError):
    """Stop the transition. Even the last attempted replacement may be live."""

    changed = ()  # Fully synced replacements only, never a recovery plan.


def _check(condition, code):
    if not condition:
        raise AdapterError(code)


def _secure_dir(fd):
    info = os.fstat(fd)
    _check(info.st_uid == 0 and not info.st_mode & 0o022, "unsafe_directory")


@contextmanager
def _directory(path, *, create=False):
    """Pin each component, refusing symlinks. Only create the final target."""
    path = Path(path)
    _check(path.anchor == "/" and len(path.parts) > 1 and ".." not in path.parts,
           "invalid_directory")
    fd = os.open("/", _DIR)
    try:
        _secure_dir(fd)
        for i, name in enumerate(path.parts[1:], 1):
            try:
                new = os.open(name, _DIR, dir_fd=fd)
            except FileNotFoundError:
                if not create or i != len(path.parts) - 1:
                    raise
                os.mkdir(name, 0o755, dir_fd=fd)
                new = os.open(name, _DIR, dir_fd=fd)
                try:
                    os.fchown(new, 0, 0)
                    os.fchmod(new, 0o755)
                    os.fsync(new)
                    os.fsync(fd)
                except BaseException:
                    os.close(new)
                    raise
            os.close(fd)
            fd = new
            _secure_dir(fd)
        yield fd
    finally:
        os.close(fd)


def _regular(fd, name):
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe_file")
    return info


def _read(fd, name):
    before = _regular(fd, name)
    _check(before.st_uid == 0 and not before.st_mode & 0o022, "unsafe_source")
    _check(0 < before.st_size <= _LIMIT, "invalid_size")
    src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(src, "rb") as stream:
        _check(os.path.samestat(before, os.fstat(src)), "file_changed")
        data = stream.read(before.st_size + 1)
    _check(len(data) == before.st_size, "file_changed")
    return data


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _load(fd, digest, suspended):
    raw = _read(fd, "SHA256SUMS")
    _check(_hash(raw) == digest, "manifest_mismatch")
    seen, methods, packaged = set(), {}, set()
    for line in raw.splitlines(keepends=True):
        match = _LINE.fullmatch(line)
        _check(match, "invalid_manifest")
        want, name = (s.decode("ascii") for s in match.groups())
        _check(name != "SHA256SUMS" and name not in seen, "duplicate_manifest_name")
        seen.add(name)
        if not name.startswith(_PREFIX):
            continue
        method = name[len(_PREFIX):-3]
        _check(name.endswith(".py") and _METHOD.fullmatch(method), "invalid_adapter_name")
        packaged.add(method)
        if method in suspended:
            continue
        data = _read(fd, name)
        _check(_hash(data) == want, "source_mismatch:" + method)
        methods[method] = (want, data)
    _check(packaged, "no_packaged_adapters")
    return methods


def _installed(fd, method, want, size):
    try:
        info = _regular(fd, method)
    except FileNotFoundError:
        return "missing"
    if info.st_uid != 0 or info.st_gid != 0:
        return "owner"
    if stat.S_IMODE(info.st_mode) != 0o755:
        return "mode"
    if info.st_size != size or _hash(_read(fd, method)) != want:
        return "digest"
    return None


def _replace(fd, method, want, data):
    tmp = ".nexus-k9-" + secrets.token_hex(16)
    out = os.open(tmp, os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=fd)
    try:
        with os.fdopen(out, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchown(out, 0, 0)
            os.fchmod(out, 0o755)
            os.fsync(out)
        _check(not _installed(fd, tmp, want, len(data)), "staging_failed:" + method)
        os.replace(tmp, method, src_dir_fd=fd, dst_dir_fd=fd)
        tmp = None
        os.fsync(fd)
    finally:
        if tmp is not None:
            os.unlink(tmp, dir_fd=fd)


def reconcile(release, manifest_sha256, *, suspended, target=TARGET, verify_only=False):
    """Return a JSON-safe receipt or raise AdapterError. Never run adapters.

    The caller must enforce selection using the active manifest and current policy.
    Extra and suspended files remain untouched even on rollback. Replacements
    are atomic per file. On error do not start workers against the partial set.
    Always restore and verify the full previous set after a failure, even when
    changed is empty. A rename can take effect before directory sync fails.
    Pass verify_only=True for a read-only check, including after a switch.
    """
    _check(os.geteuid() == 0, "root_required")
    _check(type(verify_only) is bool, "invalid_mode")
    _check(isinstance(suspended, (tuple, list, set, frozenset)) and
           all(isinstance(s, str) and _METHOD.fullmatch(s) for s in suspended),
           "invalid_suspension_list")
    suspended = frozenset(suspended)
    changed = []
    try:
        with _directory(release) as source:
            methods = _load(source, manifest_sha256, suspended)
            with _directory(target, create=not verify_only) as dest:
                _check(not os.path.samestat(os.fstat(source), os.fstat(dest)), "same_directory")
                _check(os.fstat(dest).st_mode & 0o001, "directory_not_searchable")
                lock = fcntl.LOCK_SH if verify_only else fcntl.LOCK_EX
                fcntl.flock(dest, lock | fcntl.LOCK_NB)
                # Refuse unsafe entries before writing any file.
                drift = {m: _installed(dest, m, want, len(data))
                         for m, (want, data) in methods.items()}
                for m, reason in drift.items():
                    if reason:
                        _check(not verify_only, reason + ":" + m)
                        _replace(dest, m, *methods[m])
                        changed.append(m)
                for m, (want, data) in methods.items():
                    _check(not _installed(dest, m, want, len(data)), "verification_failed:" + m)
                if not verify_only:
                    os.fsync(dest)
                extra = set(os.listdir(dest)).difference(methods, suspended)
                warnings = ["suspended:" + m for m in sorted(suspended)]
                warnings.extend("extra:" + (m if _METHOD.fullmatch(m) else "unmanaged_file")
                                for m in sorted(extra))
                return {"manifest": manifest_sha256, "verified": sorted(methods),
                        "changed": changed, "warnings": warnings}
    except AdapterError as exc:
        exc.changed = tuple(changed)
        raise
    except OSError as exc:
        error = AdapterError("adapter_io:" + str(exc.errno))
        error.changed = tuple(changed)
        raise error from None
