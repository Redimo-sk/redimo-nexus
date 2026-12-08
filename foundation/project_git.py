# SPDX-License-Identifier: AGPL-3.0-only
"""Git operations in private, project-specific working directories managed by Nexus."""
import base64
import binascii
import contextlib
import hashlib
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time


PREVIEW = 64 * 1024
MAX_FILE = 512 * 1024
MAX_STAGE = 32 * 1024 * 1024
MAX_BUNDLE = 16 * 1024 * 1024
_BUNDLE_SLOT = threading.BoundedSemaphore(1)
MAX_ROWS = 200
STATS_BYTES = 8 * 1024 * 1024  # Combined size of changed working files and their base blobs.
STATS_OUTPUT = 64 * 1024
STATS_SECONDS = 2
EMPTY_REVISION = "uninitialized"
PROTECTED = {".git", ".ssh", ".gnupg", ".aws", ".azure", ".netrc", "_netrc", ".git-credentials",
             ".npmrc", ".pypirc", "credentials.json", "id_rsa", "id_ed25519", ".env"}
PRIVATE_TEXT = re.compile(rb"-----BEGIN [^\r\n]*PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}")


class ProjectGitError(Exception):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code = code
        self.status = status


def fail(code, status=400):
    raise ProjectGitError(code, status)


def linked(path):
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def workspace(root, project_id):
    if type(project_id) is not int or not 1 <= project_id <= 2**63 - 1:
        fail("invalid_project")
    root = Path(root)
    if not root.is_absolute() or linked(root) or not root.is_dir():
        fail("repository_storage_unavailable", 503)
    repo = root / str(project_id)
    if linked(repo) or (repo.exists() and not repo.is_dir()):
        fail("unsafe_repository", 409)
    return repo


@contextlib.contextmanager
def lock_project(root, project_id):
    repo = workspace(root, project_id)
    locks = repo.parent / ".nexus-locks"
    if linked(locks):
        fail("unsafe_repository", 409)
    locks.mkdir(mode=0o700, exist_ok=True)
    lock = locks / f"{project_id}.lock"
    if linked(lock):
        fail("unsafe_repository", 409)
    with lock.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                if stream.tell() == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fail("repository_busy", 409)
        yield repo


def run_git(repo, args, *, data=None, env=None, ok=(0,), limit=4 * 1024 * 1024, truncate=False, pack_limits=False,
            timeout=20):
    # Do not inherit credentials, Git config overrides, proxy settings or an SSH agent.
    proc_env = {k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "PATHEXT")
                if k in os.environ}
    proc_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1",
                    GIT_LITERAL_PATHSPECS="1", GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0",
                    GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
                    GIT_CEILING_DIRECTORIES=str(repo.parent), LC_ALL="C", TZ="UTC")
    if env:
        proc_env.update(env)  # Internal callers only. No request parameter is an environment mapping.
    command = ["git", "--no-pager", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
               "-c", "core.untrackedCache=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false",
               "-c", "submodule.recurse=false", "-c", "core.protectNTFS=true",
               "-c", "commit.gpgSign=false", "-c", "credential.helper=", "-c", "color.ui=false", *args]
    grouped = pack_limits and os.name == "posix"
    if pack_limits and sys.platform.startswith("linux"):
        # Set hard limits for Git and its pack-objects subprocess before either starts.
        if not os.access("/usr/bin/prlimit", os.X_OK):
            fail("bundle_generation_failed", 503)
        command = ["/usr/bin/prlimit", "--as=536870912", "--cpu=15", "--core=0", "--", *command]
    try:
        process = subprocess.Popen(command, cwd=repo, env=proc_env, stdin=subprocess.PIPE if data is not None
                                   else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   start_new_session=grouped)
    except FileNotFoundError:
        fail("git_unavailable", 503)
    output = bytearray()

    def stop():
        try:
            if grouped:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except ProcessLookupError:
            pass

    def read_output():
        with process.stdout as stdout:
            while chunk := stdout.read(65536):
                output.extend(chunk[:max(0, limit + 1 - len(output))])
                if len(output) > limit and not truncate:
                    stop()
                    break

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    writer = None
    if data is not None:
        def write_input():
            try:
                with process.stdin as stdin:
                    stdin.write(data)
            except OSError:
                pass  # The exit code reports early termination or timeout.
        writer = threading.Thread(target=write_input, daemon=True)
        writer.start()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop()
        process.wait()
        fail("git_timeout", 503)
    finally:
        reader.join(timeout=3)
        if writer:
            writer.join(timeout=3)
    if reader.is_alive() or (len(output) > limit and not truncate):
        fail("git_output_limit", 413)
    if process.returncode not in ok:
        fail("git_operation_failed", 409)
    return process.returncode, bytes(output)


def require_repo(repo):
    meta = repo / ".git"
    if linked(meta) or not meta.is_dir() or linked(meta / "config"):
        fail("repository_not_initialized", 409)
    if not (meta / "nexus-managed").is_file() or linked(meta / "nexus-managed"):
        fail("unmanaged_repository", 409)
    if any(linked(meta / p) for p in ("HEAD", "index", "objects", "refs", "refs/heads", "objects/info")):
        fail("unsafe_repository", 409)
    if any(os.path.lexists(meta / p) for p in ("commondir", "config.worktree", "objects/info/alternates")):
        fail("unsafe_repository", 409)
    # A Git config from an external tool can enable executable filters or include another file.
    _, raw = run_git(repo, ["config", "--file", str(meta / "config"), "--no-includes", "--null", "--list"])
    for pair in raw.split(b"\0"):
        if not pair:
            continue
        key, _, value = pair.partition(b"\n")
        if key in (b"core.repositoryformatversion", b"core.filemode", b"core.logallrefupdates", b"core.symlinks",
                   b"core.ignorecase", b"core.precomposeunicode"):
            continue
        if key == b"core.bare" and value.lower() == b"false":
            continue
        if key == b"remote.origin.url" and re.fullmatch(rb"https://github\.com/[\w.-]+/[\w.-]+/?", value, re.ASCII):
            continue
        if key == b"remote.origin.fetch" and value == b"+refs/heads/*:refs/remotes/origin/*":
            continue
        if re.fullmatch(rb"branch\..+\.remote", key) and value == b"origin":
            continue
        if re.fullmatch(rb"branch\..+\.merge", key) and value.startswith(b"refs/heads/"):
            continue
        fail("unsupported_repository_config", 409)


def identity(repo):
    ref, branch = run_git(repo, ["symbolic-ref", "--quiet", "HEAD"], ok=(0, 1))
    code, head = run_git(repo, ["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], ok=(0, 1))
    return (None if ref or not branch.startswith(b"refs/heads/") else
            branch.removeprefix(b"refs/heads/").rstrip(b"\n").decode("utf-8", "replace"),
            None if code else head.strip().decode("ascii"))


def protected(path):
    parts = path.casefold().split("/")
    return any(s in PROTECTED or s.startswith(".env.") or s.endswith((".key", ".p12", ".pfx", ".pem"))
               for s in parts)


def checked_path(repo, path):
    if not isinstance(path, str) or not 1 <= len(path) <= 1024 or not path.isprintable():
        fail("invalid_repository_path")
    if any(c in path for c in ("\\", ":")) or protected(path):
        fail("protected_repository_path", 403)
    dest = repo
    for component in path.split("/"):
        if (component in ("", ".", "..") or component.endswith((".", " ")) or
                re.fullmatch(r"(?i)(?:con|nul|prn|aux|com[0-9]|lpt[0-9])(?:\..*)?", component)):
            fail("invalid_repository_path")
        dest /= component
        if linked(dest):
            fail("unsafe_repository_path", 409)
        if os.name == "nt" and dest.exists() and dest.samefile(repo / ".git"):
            fail("protected_repository_path", 403)
        if dest != repo / path and (dest / ".git").exists():
            fail("nested_repository", 409)
    if dest.exists() and not stat.S_ISREG(dest.stat().st_mode):
        fail("not_a_regular_file", 409)
    return dest


def status_data(repo):
    _, raw = run_git(repo, ["status", "--porcelain=v1", "--no-renames", "-z", "--untracked-files=all",
                            "--ignore-submodules=all"])
    entries = []
    fingerprint = hashlib.sha256(raw)
    for line in raw.split(b"\0"):
        if not line:
            continue
        name = os.fsdecode(line[3:])
        try:
            name.encode("utf-8")
            file = checked_path(repo, name)
            blocked = False
            if file.exists():
                info = file.stat()
                fingerprint.update(f"{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}\0".encode())
        except (ProjectGitError, UnicodeError):
            blocked = True
            name = line[3:].decode("utf-8", "replace")
        entries.append({"path": name, "index": chr(line[0]), "worktree": chr(line[1]), "protected": blocked})
    return entries, fingerprint


def snapshot(repo):
    branch, head = identity(repo)
    entries, fingerprint = status_data(repo)
    fingerprint.update(repr((branch, head)).encode("utf-8"))
    _, refs = run_git(repo, ["for-each-ref", "--format=%(refname)%00%(objectname)", "refs/heads/"])
    fingerprint.update(refs)
    index = repo / ".git/index"
    if index.exists():
        with index.open("rb") as stream:
            while chunk := stream.read(65536):
                fingerprint.update(chunk)
    return branch, head, entries, fingerprint.hexdigest()


def get_revision(repo):
    return snapshot(repo)[-1]


def diff_stats(repo, head, entries):
    """Native numstat of the index-tracked working tree against HEAD (the empty tree before the first commit).

    An untracked file has no line count until staged. A binary mark excludes that file from line counts.
    If the entire comparison cannot be measured within bounds, return no statistic.
    """
    tracked = [e for e in entries if e["index"] != "?"]
    if len(tracked) > MAX_ROWS or any(e["protected"] or e["index"] + e["worktree"] in
                                     {"DD", "AU", "UD", "UA", "DU", "AA", "UU"} for e in tracked):
        return None
    counts = {"added": 0, "deleted": 0, "complete": True, "binary_files": 0}
    if not tracked:
        return counts
    deadline = time.monotonic() + STATS_SECONDS

    def measure(args, data=None):
        left = deadline - time.monotonic()
        if left <= 0:
            fail("git_timeout", 503)
        return run_git(repo, args, data=data, limit=STATS_OUTPUT, timeout=left, pack_limits=True)[1]

    try:
        size = 0
        paths = []
        for row in tracked:
            target = checked_path(repo, row["path"])
            if target.exists():
                size += target.stat().st_size
                if size > STATS_BYTES:
                    return None
            paths.append(os.fsencode(row["path"]))
        if head:
            # Include the bytes Git must compare for deletions and replacements with smaller files.
            # Numeric object sizes are read without loading the old blobs into this Python process.
            keys = [head.encode("ascii") + b":" + path for path in paths]
            sizes = measure(["cat-file", "--batch-check=%(objecttype) %(objectsize)"], b"\n".join(keys) + b"\n")
            lines = sizes.splitlines()
            if len(lines) != len(keys):
                return None
            for key, line in zip(keys, lines):
                if line == key + b" missing":  # An added path has no base blob.
                    continue
                m = re.fullmatch(rb"blob ([0-9]+)", line)
                if not m:
                    return None
                size += int(m[1])
                if size > STATS_BYTES:
                    return None
            base = head
        else:
            # Git knows the empty tree in its repository's object format. No '-w': no object is created.
            base = measure(["hash-object", "-t", "tree", "--stdin"], b"").strip().decode("ascii")
        # Git diff can otherwise refresh the real index even though this is a read-only request.
        raw = measure(["-c", "diff.autoRefreshIndex=false", "diff", "--numstat", "-z", "--no-ext-diff",
                       "--no-textconv", "--ignore-submodules=all",
                       "--find-renames", "-l" + str(MAX_ROWS), base, "--"])
        if raw and not raw.endswith(b"\0"):
            return None
        fields = iter(raw.split(b"\0")[:-1])
        for item in fields:
            a, d, name = item.split(b"\t", 2)
            if not name:  # NUL-delimited numstat emits the old and new rename paths as separate fields.
                if not next(fields, None) or not next(fields, None):
                    return None
            if (a, d) == (b"-", b"-"):
                counts["binary_files"] += 1
                counts["complete"] = False
            elif a.isdigit() and d.isdigit():
                counts["added"] += int(a)
                counts["deleted"] += int(d)
            else:
                return None
        return counts
    except (ProjectGitError, OSError, UnicodeError, ValueError):
        # A refused comparison or a file changing out of band must not disable normal Git operations.
        return None


def summary(repo):
    if not os.path.lexists(repo / ".git"):
        return {"initialized": False, "branch": None, "head": None, "head_state": "uninitialized",
                "diff_stats": None, "revision": EMPTY_REVISION,
                "changes": [], "branches": [], "commits": [], "truncated": False}
    require_repo(repo)
    branch, head, entries, revision = snapshot(repo)
    _, refs = run_git(repo, ["for-each-ref", "--count=201", "--format=%(refname:lstrip=2)%00%(objectname)",
                             "refs/heads/"])
    branches = []
    for line in refs.splitlines():
        name, oid = line.split(b"\0")
        branches.append({"name": name.decode("utf-8", "replace"), "head": oid.decode("ascii")})
    commits = []
    if head:
        _, history = run_git(repo, ["log", "-51", "--no-show-signature", "--format=%H%x00%aI%x00%s", "-z", "HEAD"])
        fields = history.removesuffix(b"\0").split(b"\0")
        for i in range(0, len(fields) - 2, 3):
            oid, date, subject = fields[i:i + 3]
            commits.append({"hash": oid.decode("ascii"), "date": date.decode("ascii"),
                            "subject": "[…]" if PRIVATE_TEXT.search(subject) else subject.decode("utf-8", "replace")[:512]})
    return {"initialized": True, "branch": branch, "head": head, "revision": revision,
            "head_state": ("branch" if branch else "detached") if head else "unborn",
            "diff_stats": diff_stats(repo, head, entries),
            "changes": entries[:MAX_ROWS], "branches": branches[:MAX_ROWS], "commits": commits[:50],
            "truncated": len(commits) > 50 or len(entries) > MAX_ROWS or len(branches) > MAX_ROWS}


def overview(root, project_id):
    with lock_project(root, project_id) as repo:
        return summary(repo)


def initialize(repo):
    repo.mkdir(mode=0o700, exist_ok=True)
    # Publish a fully initialized metadata directory, keeping pre-existing project files intact.
    with tempfile.TemporaryDirectory(dir=repo.parent / ".nexus-locks") as tmp:
        staging = Path(tmp)
        run_git(staging, ["init", "--template=", "--initial-branch=main", "."])
        (staging / ".git/nexus-managed").write_bytes(b"1\n")
        if os.path.lexists(repo / ".git"):
            fail("repository_already_initialized", 409)
        (staging / ".git").rename(repo / ".git")


def put_file(repo, path, encoded, *, revision, replace):
    dest = checked_path(repo, path)
    if replace:
        # An absent, untracked, conflicted, symlink or submodule entry is never a replace target.
        _, record = run_git(repo, ["ls-files", "--stage", "-z", "--", path])
        if (not dest.is_file() or record.count(b"\0") != 1 or not re.fullmatch(
                rb"100(?:644|755) [0-9a-f]{40} 0", record.partition(b"\t")[0])):
            fail("tracked_file_required", 409)
        original_mode = stat.S_IMODE(dest.stat().st_mode) & 0o777
    else:
        if dest.exists():
            fail("file_already_exists", 409)
        # check-ignore takes pathnames and rejects Git's global literal-pathspec magic.
        ignored, _ = run_git(repo, ["check-ignore", "--no-index", "--quiet", "--", path],
                             env={"GIT_LITERAL_PATHSPECS": "0"}, ok=(0, 1))
        if ignored == 0:
            fail("file_ignored", 409)
    if not isinstance(encoded, str) or len(encoded) > ((MAX_FILE + 2) // 3) * 4:
        fail("invalid_file_size", 413)
    try:
        data = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        fail("invalid_file_encoding")
    if len(data) > MAX_FILE:
        fail("invalid_file_size", 413)
    if PRIVATE_TEXT.search(data):
        fail("protected_repository_content", 403)
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Finish the upload outside the work tree. Both publication operations are atomic.
    tmp = tempfile.NamedTemporaryFile(dir=repo.parent / ".nexus-locks", delete=False)
    staged = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        checked_path(repo, path)
        try:
            if replace:
                if get_revision(repo) != revision:
                    fail("stale_repository", 409)
                staged.chmod(original_mode)
                os.replace(staged, dest)
            else:
                os.link(staged, dest)
        except FileExistsError:
            fail("file_already_exists", 409)
        except OSError:
            fail("file_publish_failed", 503)
    finally:
        staged.unlink(missing_ok=True)


def branch_name(repo, value):
    if not isinstance(value, str) or not 1 <= len(value) <= 200 or not value.isprintable() or value.startswith("-"):
        fail("invalid_branch")
    ok, output = run_git(repo, ["check-ref-format", "--branch", value], ok=(0, 128))
    if ok or output.rstrip(b"\n") != value.encode():
        fail("invalid_branch")
    return value


def diff(repo, row, staged):
    path = row["path"]
    if type(staged) is not bool:
        fail("invalid_diff")
    if row["index"] == "?" and not staged:
        args = ["diff", "--no-index", "--no-ext-diff", "--no-textconv", "--", os.devnull, path]
    else:
        args = ["diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]
        if staged:
            args.append("--cached")
        args.extend(["--", path])
    _, patch = run_git(repo, args, ok=(0, 1), limit=PREVIEW + 1024, truncate=True)
    if PRIVATE_TEXT.search(patch):
        fail("protected_repository_content", 403)
    return {"path": path, "staged": staged, "diff": patch[:PREVIEW].decode("utf-8", "replace"),
            "truncated": len(patch) > PREVIEW}


def commit_detail(repo, head, oid):
    if not isinstance(oid, str) or not re.fullmatch("[0-9a-f]{40}", oid):
        fail("invalid_commit")
    if not head:
        fail("commit_not_found", 404)
    code, kind = run_git(repo, ["cat-file", "-t", oid], ok=(0, 128))
    if code or kind.strip() != b"commit":
        fail("commit_not_found", 404)
    ancestor, _ = run_git(repo, ["merge-base", "--is-ancestor", oid, head], ok=(0, 1))
    if ancestor:
        fail("commit_not_found", 404)
    _, parent_ids = run_git(repo, ["rev-list", "--parents", "--max-count=1", oid])
    parents = parent_ids.split()[1:]
    # Root commits are compared with the empty tree, merges with their first parent.
    endpoints = [parents[0].decode("ascii"), oid] if parents else [oid]
    command = ["diff-tree", "--root", "--no-commit-id", "--no-renames", "-r"]
    _, raw = run_git(repo, [*command, "--name-status", "-z", *endpoints, "--"])
    fields = raw.removesuffix(b"\0").split(b"\0")
    files = []
    redacted = False
    for i in range(0, len(fields) - 1, 2):
        name = fields[i + 1].decode("utf-8", "replace")
        concealed = protected(name) or not name.isprintable()
        redacted |= concealed
        files.append({"path": name, "status": fields[i].decode("ascii"), "protected": concealed})
    patch = b""
    if not redacted:
        _, patch = run_git(repo, [*command, "--patch", "--no-ext-diff", "--no-textconv",
                                  *endpoints, "--"], limit=PREVIEW + 1024, truncate=True)
        redacted = bool(PRIVATE_TEXT.search(patch))
    _, metadata = run_git(repo, ["show", "-s", "--no-show-signature", "--format=%aI%x00%s", oid])
    date, _, subject = metadata.rstrip(b"\n").partition(b"\0")
    return {"hash": oid, "date": date.decode("ascii"),
            "subject": "[…]" if PRIVATE_TEXT.search(subject) else subject.decode("utf-8", "replace")[:512],
            "files": files[:MAX_ROWS], "redacted": redacted,
            "diff": "" if redacted else patch[:PREVIEW].decode("utf-8", "replace"),
            "truncated": len(files) > MAX_ROWS or len(patch) > PREVIEW}


def export_bundle(repo, branch, head, revision):
    if not head:
        fail("first_commit_required", 409)
    if not branch:
        fail("detached_head", 409)
    if any(os.path.lexists(repo / ".git" / name) for name in ("shallow", "info/grafts")):
        fail("bundle_incomplete_history", 409)
    if not _BUNDLE_SLOT.acquire(blocking=False):
        fail("repository_busy", 409)
    try:
        # Stream one full, unfiltered branch to a bounded buffer. No temporary file or network.
        ref = f"refs/heads/{branch}"
        try:
            _, raw = run_git(repo, ["-c", "pack.threads=1", "-c", "pack.windowMemory=8m",
                                    "-c", "pack.deltaCacheSize=2m", "-c", "core.deltaBaseCacheLimit=4m",
                                    "bundle", "create", "--version=2", "-", ref],
                             limit=MAX_BUNDLE, pack_limits=True)
        except ProjectGitError as exc:
            if exc.code == "git_output_limit":
                fail("bundle_too_large", 413)
            if exc.code == "git_operation_failed":
                fail("bundle_generation_failed", 503)
            raise
        prefix = f"# v2 git bundle\n{head} {ref}\n\nPACK".encode()
        if not raw.startswith(prefix) or get_revision(repo) != revision:
            fail("stale_repository", 409)
        return {"branch": branch, "head": head, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                "content_base64": base64.b64encode(raw).decode("ascii")}
    finally:
        _BUNDLE_SLOT.release()


def contains_private(file):
    with file.open("rb") as stream:
        overlap = b""
        while chunk := stream.read(65536):
            data = overlap + chunk
            if PRIVATE_TEXT.search(data):
                return True
            overlap = data[-128:]
    return False


def action(root, project_id, payload):
    if type(payload) is not dict:
        fail("invalid_repository_request")
    op = payload.get("action")
    if op not in ("init", "diff", "stage", "unstage", "commit", "branch_create", "branch_switch", "add_file",
                  "update_file", "commit_detail", "export_bundle"):
        fail("invalid_repository_action")
    with lock_project(root, project_id) as repo:
        if op == "init":
            if payload.get("revision") != EMPTY_REVISION or os.path.lexists(repo / ".git"):
                fail("stale_repository", 409)
            initialize(repo)
            return summary(repo)
        require_repo(repo)
        branch, head, entries, revision = snapshot(repo)
        if payload.get("revision") != revision:
            fail("stale_repository", 409)
        if op == "commit_detail":
            return commit_detail(repo, head, payload.get("hash"))
        if op == "export_bundle":
            return export_bundle(repo, branch, head, revision)
        if op in ("add_file", "update_file"):
            put_file(repo, payload.get("path"), payload.get("content_base64"),
                     revision=revision, replace=op == "update_file")
        elif op in ("stage", "unstage", "diff"):
            path = payload.get("path")
            file = checked_path(repo, path)
            row = next((entry for entry in entries if entry["path"] == path), None)
            if not row:
                fail("file_not_changed", 409)
            if op == "diff":
                return diff(repo, row, payload.get("staged", False))
            if op == "stage":
                if file.exists():
                    if file.stat().st_size > MAX_STAGE:
                        fail("file_too_large_to_stage", 413)
                    if contains_private(file):
                        fail("protected_repository_content", 403)
                run_git(repo, ["add", "--", path])
            elif head:
                run_git(repo, ["restore", "--staged", "--", path])
            else:
                run_git(repo, ["rm", "--cached", "--", path])
        elif op == "commit":
            message = payload.get("message")
            if (not isinstance(message, str) or not message.strip() or len(message.encode()) > 8192
                    or "\x00" in message or PRIVATE_TEXT.search(message.encode())):
                fail("invalid_commit_message")
            if not branch:
                fail("detached_head", 409)
            staged = [row for row in entries if row["index"] not in (" ", "?")]
            if not staged:
                fail("nothing_staged", 409)
            if any(row["protected"] for row in staged):
                fail("protected_repository_path", 403)
            # A local project tool can also stage a file. Check the actual staged delta.
            _, delta = run_git(repo, ["diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-color",
                                      "--no-renames", "--unified=0"], limit=MAX_STAGE)
            if any(line.startswith(b"+") and PRIVATE_TEXT.search(line) for line in delta.splitlines()):
                fail("protected_repository_content", 403)
            run_git(repo, ["-c", "user.name=Redimo Nexus", "-c", "user.email=nexus@localhost",
                           "commit", "--quiet", "-F", "-"], data=message.encode())
        else:
            name = branch_name(repo, payload.get("branch"))
            if not head:
                fail("first_commit_required", 409)
            if op == "branch_create":
                exists, _ = run_git(repo, ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"], ok=(0, 1))
                if exists == 0:
                    fail("branch_already_exists", 409)
                run_git(repo, ["branch", "--", name, "HEAD"])
            else:
                if entries:
                    fail("working_tree_not_clean", 409)
                exists, _ = run_git(repo, ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"], ok=(0, 1))
                if exists:
                    fail("branch_not_found", 404)
                run_git(repo, ["switch", "--no-guess", "--no-overwrite-ignore", "--", name])
        return summary(repo)
