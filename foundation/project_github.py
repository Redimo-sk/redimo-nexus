# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Owner's project-scoped GitHub connection. GET of the portal uses only local state."""
import base64
import binascii
import datetime
import http.client
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile
from urllib.parse import quote

import project_git


_SLUG = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9_.-]{1,100}")
_SHA = re.compile(r"[0-9a-f]{40}")
_MAX_JSON = 1024 * 1024
_MAX_PACK = 16 * 1024 * 1024
_MAX_REPOSITORY_KIB = 256 * 1024
_BINDING = "nexus-github.json"
_PR_ERRORS = frozenset(("github_remote_forbidden", "github_rate_limited", "github_remote_unavailable"))
# Codes that can be persisted by an inspection. Do not copy unrecognized text from disk into responses.
_INSPECTION_STATES = frozenset("""
    public private private_or_missing rate_limited repository_changed unavailable invalid_github_branch
    github_authentication_required github_broker_invalid_response github_broker_unavailable
    github_central_lease_expired github_central_lease_scope_mismatch github_invalid_api_response
    github_invalid_project_policy github_invalid_record github_invalid_request github_operation_not_granted
    github_rate_limited github_read_authorization_required github_remote_conflict github_remote_forbidden
    github_remote_not_found github_remote_unavailable github_repository_scope_mismatch github_request_too_large
    github_unsafe_central_lease github_unsafe_project_policy github_vault_lease_unavailable github_worker_unavailable
""".split())


class GitHubError(ValueError):
    def __init__(self, code, status=400):
        self.code = code
        self.status = status
        super().__init__(code)


def _slug(value):
    if not isinstance(value, str):
        raise GitHubError("invalid_github_repository")
    slug = value.strip().removeprefix("https://github.com/").removesuffix("/").removesuffix(".git")
    if not _SLUG.fullmatch(slug) or slug.split("/")[1] in (".", "..") or ".." in slug or slug.endswith(".git"):
        raise GitHubError("invalid_github_repository")
    return slug


def _branch(value):
    if not isinstance(value, str) or not value or len(value) > 250 or value.startswith(("-", "/", ".")):
        raise GitHubError("invalid_github_branch")
    if (value.endswith(("/", ".")) or any(x in value for x in ("..", "@{", "//"))
            or any(ord(c) < 33 or ord(c) == 127 or c in "~^:?*[\\" for c in value)
            or any(part.startswith(".") or part.endswith(".lock") for part in value.split("/"))):
        raise GitHubError("invalid_github_branch")
    return value


def _github(path):
    # The origin never comes from URL input, remote configuration or an HTTP redirect.
    conn = http.client.HTTPSConnection("api.github.com", timeout=5)
    try:
        conn.request("GET", path, headers={"Accept": "application/vnd.github+json",
                     "User-Agent": "Redimo-Nexus", "X-GitHub-Api-Version": "2022-11-28"})
        response = conn.getresponse()
        if response.status == 404:
            raise GitHubError("private_or_missing", 404)
        if response.status == 429 or (response.status == 403 and response.getheader("X-RateLimit-Remaining") == "0"):
            raise GitHubError("rate_limited", 429)
        if response.status in (301, 302, 307, 308):
            raise GitHubError("repository_changed", 409)
        if response.status != 200:
            raise GitHubError("unavailable", 502)
        raw = response.read(_MAX_JSON + 1)
        if len(raw) > _MAX_JSON:
            raise GitHubError("unavailable", 502)
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError) as exc:
            raise GitHubError("unavailable", 502) from exc
    except (OSError, http.client.HTTPException) as exc:
        raise GitHubError("unavailable", 502) from exc
    finally:
        conn.close()


def _load(repo):
    file = repo / ".git" / _BINDING
    try:
        meta = file.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise GitHubError("github_binding_unavailable", 409) from exc
    if not stat.S_ISREG(meta.st_mode) or meta.st_size > _MAX_JSON or meta.st_nlink != 1:
        raise GitHubError("github_binding_unavailable", 409)
    try:
        row = json.loads(file.read_bytes())
        if not isinstance(row, dict) or _slug(row["repository"]) != row["repository"]:
            raise ValueError()
        # A damaged cache must never grant a permission, expose arbitrary state text,
        # or get silently overwritten by refresh/connect/disconnect.
        state = row["state"]
        if not isinstance(state, str) or state not in _INSPECTION_STATES:
            raise ValueError()
        remote_id = row.get("repository_id")
        if remote_id is not None and (type(remote_id) is not int or remote_id <= 0 or "broker" not in row):
            raise ValueError()
        if any(type(row[k]) is not bool for k in ("broker", "fetch_limited") if k in row):
            raise ValueError()
        perms = row["permissions"]
        if not isinstance(perms, dict) or any(type(v) is not bool for v in perms.values()):
            raise ValueError()
        pr_error = row.get("pull_requests_error")
        if pr_error is not None and (not isinstance(pr_error, str) or pr_error not in _PR_ERRORS):
            raise ValueError()
        default = row["default_branch"]
        if state in ("public", "private"):
            _branch(default)
            if (not remote_id or perms.get("read") is not True or "broker" not in row
                    or (state == "private" and not row["broker"])):
                raise ValueError()
        elif default is not None or perms:
            raise ValueError()
        if not isinstance(row["pull_requests"], list) or len(row["pull_requests"]) > 20:
            raise ValueError()
        _pulls(row["pull_requests"])
        upstreams = row.get("upstreams", {})
        if not isinstance(upstreams, dict):
            raise ValueError()
        for local, remote in upstreams.items():
            _branch(local)
            _branch(remote)
        if not isinstance(row["updated_at"], str):
            raise ValueError()
        datetime.datetime.fromisoformat(row["updated_at"])
        return row
    except (ValueError, KeyError, TypeError, RecursionError, OSError) as exc:
        raise GitHubError("github_binding_unavailable", 409) from exc


def _store(repo, state):
    directory = repo / ".git"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                     prefix="nexus-github-", delete=False) as handle:
        name = Path(handle.name)
        try:
            json.dump(state, handle)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            name.unlink(missing_ok=True)
            raise
    try:
        os.replace(name, directory / _BINDING)
    finally:
        name.unlink(missing_ok=True)


def _metadata(record):
    slug = record["repository"]
    row = _github("/repos/" + slug)
    if not isinstance(row, dict) or not isinstance(row.get("full_name"), str) or type(row.get("id")) is not int:
        raise GitHubError("unavailable", 502)
    if (row["full_name"].lower() != slug.lower() or row.get("private") is not False
            or (record.get("repository_id") is not None and record["repository_id"] != row["id"])):
        raise GitHubError("repository_changed", 409)
    size = row.get("size")
    if type(size) is not int or size < 0:
        raise GitHubError("unavailable", 502)
    return row["id"], _branch(row.get("default_branch")), size


def _broker(project_id, slug, action, arguments):
    import github_project_broker
    try:
        return github_project_broker.operation(project_id, slug, action, arguments)
    except ValueError as exc:
        code = str(exc)
        if not re.fullmatch(r"github_[a-z_]{1,60}", code):
            code = "github_broker_unavailable"
        raise GitHubError(code, 409) from exc


def _pulls(items):
    if not isinstance(items, list):
        raise GitHubError("unavailable", 502)
    pulls = []
    for item in items[:20]:
        if not isinstance(item, dict) or type(item.get("number")) is not int or item["number"] <= 0:
            raise GitHubError("unavailable", 502)
        if not isinstance(item.get("title"), str) or type(item.get("draft")) is not bool:
            raise GitHubError("unavailable", 502)
        pulls.append({"number": item["number"], "title": item["title"][:300], "draft": item["draft"]})
    return pulls


def _inspect_broker(project_id, record):
    row = _broker(project_id, record["repository"], "inspect", {})
    if row is None:
        return None
    if not isinstance(row, dict) or not isinstance(row.get("repository"), str):
        raise GitHubError("github_broker_invalid_response", 502)
    if (row["repository"].lower() != record["repository"].lower() or type(row.get("repository_id")) is not int
            or row["repository_id"] <= 0
            or (record.get("repository_id") is not None and record["repository_id"] != row["repository_id"])):
        raise GitHubError("repository_changed", 409)
    permissions = row.get("permissions")
    if (not isinstance(permissions, dict) or permissions.get("read") is not True
            or type(row.get("private")) is not bool):
        raise GitHubError("github_read_authorization_required", 403)
    grants = {k: permissions.get(k) is True for k in ("read", "fetch", "publish", "draft_pr")}
    # Older brokers only reported the draft grant. A newer explicit denial wins.
    grants["list_pr"] = permissions.get("list_pr", grants["draft_pr"]) is True
    pr_error = row.get("pull_requests_error")
    if pr_error is not None and (not isinstance(pr_error, str) or pr_error not in _PR_ERRORS or not grants["list_pr"]):
        raise GitHubError("github_broker_invalid_response", 502)
    grants["draft_pr"] = grants["draft_pr"] and grants["list_pr"] and pr_error is None
    return {"repository_id": row["repository_id"], "default_branch": _branch(row.get("default_branch")),
            "state": "private" if row["private"] else "public", "broker": True,
            "permissions": grants, "pull_requests_error": pr_error,
            "pull_requests": _pulls(row.get("pull_requests")) if grants["list_pr"] and pr_error is None else []}


def _refresh(repo, project_id, record):
    record = dict(record)
    record["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        grant = _inspect_broker(project_id, record)
        if grant is not None:
            record.update(grant)
        elif record.get("broker"):
            raise GitHubError("github_read_authorization_required", 403)
        else:
            remote_id, branch, size = _metadata(record)
            items = _github("/repos/" + record["repository"] + "/pulls?state=open&per_page=20&sort=updated")
            record.update(repository_id=remote_id, default_branch=branch, state="public", broker=False,
                          permissions={"read": True, "fetch": size <= _MAX_REPOSITORY_KIB, "list_pr": True},
                          fetch_limited=size > _MAX_REPOSITORY_KIB, pull_requests=_pulls(items), pull_requests_error=None)
    except GitHubError as exc:
        code = exc.code if exc.code in _INSPECTION_STATES else "unavailable"
        record.update(state=code, pull_requests=[], pull_requests_error=None, permissions={}, default_branch=None)
    _store(repo, record)
    return record


def _ref(record, branch):
    return f"refs/remotes/nexus-github/{record['repository_id']}/{_branch(branch)}"


def _snapshot(repo, record, state=None):
    result = {"connected": bool(record), "state": state or "disconnected", "repository": None,
              "url": None, "default_branch": None, "branches_url": None, "pulls_url": None,
              "compare_url": None, "pull_requests": [], "pull_requests_error": None, "ahead": None, "behind": None,
              "updated_at": None, "capabilities": {"fetch": False, "pull": False, "push": False, "list_pr": False, "draft_pr": False}}
    if not record:
        return result
    slug = _slug(record["repository"])
    url = "https://github.com/" + slug
    current, head = project_git.identity(repo)
    default = record.get("default_branch")
    available = record.get("state") in ("private", "public")
    permissions = record.get("permissions", {})
    # A cached anonymous public listing from an older release was fetched in full.
    legacy_list = permissions.get("draft_pr") is True or (record.get("broker") is False and record["state"] == "public")
    can_list = available and permissions.get("list_pr", legacy_list) is True
    pr_error = record.get("pull_requests_error") if can_list else None
    upstream = record.get("upstreams", {}).get(current, current)
    branch = upstream if head else default
    result.update(repository=slug, url=url, branches_url=url + "/branches", pulls_url=url + "/pulls",
                  pull_requests_error=pr_error,
                  fetch_limited=not record.get("broker") and record.get("fetch_limited", False),
                  default_branch=default, updated_at=record.get("updated_at"), state=record["state"])
    for row in (record.get("pull_requests", []) if can_list and pr_error is None else ()):
        number = row["number"]
        if type(number) is int and number > 0:
            result["pull_requests"].append({"number": number, "title": row["title"], "draft": row["draft"],
                                           "url": f"{url}/pull/{number}"})
    if current and default and current != default:
        result["compare_url"] = f"{url}/compare/{quote(_branch(default), safe='')}...{quote(_branch(current), safe='')}?expand=1"
    elif not default:
        result["compare_url"] = url + "/compare"
    can_fetch = bool(available and branch and permissions.get("fetch"))
    result["capabilities"].update(fetch=can_fetch, pull=bool(can_fetch and current), list_pr=can_list,
                                  push=bool(available and head and current and permissions.get("publish")),
                                  draft_pr=bool(can_list and pr_error is None and head and current and current != default and permissions.get("draft_pr")))
    if available and current and head:
        ref = _ref(record, upstream)
        code, _ = project_git.run_git(repo, ["show-ref", "--verify", "--quiet", ref], ok=(0, 1))
        if code == 0:
            _, raw = project_git.run_git(repo, ["rev-list", "--left-right", "--count", "HEAD..." + ref])
            result["ahead"], result["behind"] = map(int, raw.split())
    return result


def overview_locked(repo, initialized):
    """Read GitHub state after the caller has locked and validated the local project."""
    if not initialized:
        return _snapshot(repo, None, "local_repo_required")
    try:
        return _snapshot(repo, _load(repo))
    except (GitHubError, OSError, project_git.ProjectGitError):
        # A GitHub read may fail independently. Neither failed validation of the
        # shared repository nor mutating operations enter this fallback.
        return {**_snapshot(repo, None, "unavailable"), "connected": None,
                "error": "github_binding_unavailable"}


def overview(root, project_id):
    with project_git.lock_project(root, project_id) as repo:
        initialized = os.path.lexists(repo / ".git")
        if initialized:
            project_git.require_repo(repo)
        return overview_locked(repo, initialized)


def _public_git(path, args, *, data=None, output=subprocess.DEVNULL):
    # Linux deployment: apply limits inside the child before Git starts. No
    # preexec_fn in the multithreaded portal, no credentials or user Git config.
    command = ["/usr/bin/prlimit", f"--fsize={_MAX_PACK}:{_MAX_PACK}", "--cpu=25:25",
               "--as=536870912:536870912", "--", "/usr/bin/git", "--no-pager",
               "-c", "credential.helper=", "-c", "http.followRedirects=false", "-c", "http.proxy=",
               "-c", "core.hooksPath=" + os.devnull, "-c", "fetch.unpackLimit=1", "-c", "gc.auto=0",
               "-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=8", *args]
    env = {"PATH": os.defpath, "HOME": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "LC_ALL": "C"}
    try:
        with subprocess.Popen(command, cwd=path, stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
                              stdout=output, stderr=subprocess.DEVNULL, env=env, start_new_session=True) as proc:
            try:
                proc.communicate(input=data, timeout=30)
            except subprocess.TimeoutExpired as exc:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                raise GitHubError("github_fetch_timeout", 503) from exc
            if proc.returncode:
                raise GitHubError("github_bounded_fetch_failed", 409)
    except OSError as exc:
        raise GitHubError("github_bounded_fetch_unavailable", 503) from exc


def _fetch_oid(repo, slug, sha):
    # Fetch one advertised branch tip into a disposable bare repo. Never let a
    # remote upload-pack write directly into persistent project storage.
    with tempfile.TemporaryDirectory(prefix="nexus-public-git-") as directory:
        scratch = Path(directory)
        _public_git(scratch, ["init", "--quiet", "--bare", "--template=", "-b", "main", "."])
        _public_git(scratch, ["fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                              "--no-auto-maintenance", "https://github.com/" + slug + ".git", sha])
        with tempfile.TemporaryFile(dir=scratch) as out:
            _public_git(scratch, ["pack-objects", "--stdout", "--revs"], data=(sha + "\n").encode(), output=out)
            if not 32 <= out.tell() <= _MAX_PACK:
                raise GitHubError("github_pack_limit", 413)
            out.seek(0)
            pack = out.read(_MAX_PACK + 1)
    _import_pack(repo, sha, pack)


def _import_pack(repo, sha, data):
    if not data.startswith(b"PACK") or not 32 <= len(data) <= _MAX_PACK:
        raise GitHubError("github_invalid_pack", 502)
    project_git.run_git(repo, ["index-pack", "--strict", "--stdin"], data=data)
    _, kind = project_git.run_git(repo, ["cat-file", "-t", sha])
    if kind.strip() != b"commit":
        raise GitHubError("github_invalid_pack", 502)


def _expected(repo, payload):
    current, head = project_git.identity(repo)
    if (not current or payload.get("expected_branch") != current or "expected_head" not in payload
            or payload["expected_head"] != head or payload.get("revision") != project_git.get_revision(repo)):
        raise GitHubError("github_local_state_changed", 409)
    return current, head


def _broker_pack(repo, project_id, record, branch):
    bundle = _broker(project_id, record["repository"], "fetch", {"branch": branch})
    if bundle is None:
        raise GitHubError("github_read_authorization_required", 403)
    if (not isinstance(bundle, dict) or type(bundle.get("repository_id")) is not int
            or bundle["repository_id"] != record["repository_id"] or bundle.get("branch") != branch
            or not isinstance(bundle.get("sha"), str) or not _SHA.fullmatch(bundle["sha"])
            or not isinstance(bundle.get("pack"), str) or len(bundle["pack"]) > 4 * ((_MAX_PACK + 2) // 3)):
        raise GitHubError("github_invalid_pack", 502)
    try:
        data = base64.b64decode(bundle["pack"], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise GitHubError("github_invalid_pack", 502) from exc
    _import_pack(repo, bundle["sha"], data)
    return bundle["sha"]


def _sync(repo, project_id, record, payload):
    current, head = _expected(repo, payload)
    if not record.get("broker") and record.get("fetch_limited"):
        raise GitHubError("github_repository_size_limit", 413)
    if record.get("state") not in ("private", "public") or not record.get("permissions", {}).get("fetch"):
        raise GitHubError("github_read_authorization_required", 409)
    slug = record["repository"]
    upstream = record.get("upstreams", {}).get(current, current)
    if record.get("broker"):
        remote_branch = _branch(upstream if head else record["default_branch"])
        sha = _broker_pack(repo, project_id, record, remote_branch)
    else:
        _, default, size = _metadata(record)
        if size > _MAX_REPOSITORY_KIB:
            raise GitHubError("github_repository_size_limit", 413)
        remote_branch = _branch(upstream if head else default)
        try:
            remote = _github(f"/repos/{slug}/git/ref/heads/{quote(remote_branch, safe='/')}")
        except GitHubError as exc:
            if exc.code == "private_or_missing":
                raise GitHubError("github_remote_branch_unavailable", 409) from exc
            raise
        obj = remote.get("object") if isinstance(remote, dict) else None
        if (not isinstance(obj, dict) or remote.get("ref") != "refs/heads/" + remote_branch
                or obj.get("type") != "commit" or not isinstance(obj.get("sha"), str) or not _SHA.fullmatch(obj["sha"])):
            raise GitHubError("github_remote_branch_unavailable", 409)
        sha = obj["sha"]
        _fetch_oid(repo, slug, sha)
    ref = _ref(record, remote_branch)
    project_git.run_git(repo, ["update-ref", ref, sha])
    if payload["action"] != "github_pull":
        return
    if project_git.identity(repo) != (current, head) or project_git.get_revision(repo) != payload["revision"]:
        raise GitHubError("github_local_state_changed", 409)
    _, changes = project_git.run_git(repo, ["status", "--porcelain=v1", "--untracked-files=normal"])
    if changes:
        raise GitHubError("github_worktree_dirty", 409)
    if head:
        code, _ = project_git.run_git(repo, ["merge-base", "--is-ancestor", sha, head], ok=(0, 1))
        if code == 0:
            return
        code, _ = project_git.run_git(repo, ["merge-base", "--is-ancestor", head, sha], ok=(0, 1))
        if code != 0:
            raise GitHubError("github_not_fast_forward", 409)
    project_git.run_git(repo, ["merge", "--ff-only", "--no-edit", "--no-overwrite-ignore", sha])
    if not head and remote_branch != current:
        record.setdefault("upstreams", {})[current] = remote_branch
        _store(repo, record)


def _publish(repo, project_id, record, payload):
    current, head = _expected(repo, payload)
    draft = payload["action"] == "github_draft_pr"
    operation = "draft_pr" if draft else "publish"
    if (not head or not record.get("broker") or not record.get("permissions", {}).get(operation)
            or record.get("state") not in ("public", "private")):
        raise GitHubError("github_write_authorization_required", 403)
    args = {"repository_id": record["repository_id"], "sha": head}
    if draft:
        base = _branch(payload.get("base"))
        title, body = payload.get("title"), payload.get("body", "")
        if (base == current or not isinstance(title, str) or not title.strip() or len(title.encode()) > 256
                or any(ord(char) < 32 for char in title)
                or not isinstance(body, str) or len(body.encode()) > 5000 or "\x00" in body):
            raise GitHubError("github_invalid_draft")
        args.update(base=base, head=current, title=title.strip(), body=body)
    else:
        args["branch"] = current
    result = _broker(project_id, record["repository"], operation, args)
    if result is None:
        raise GitHubError("github_write_authorization_required", 403)
    if (not isinstance(result, dict) or type(result.get("repository_id")) is not int
            or result["repository_id"] != record["repository_id"]):
        raise GitHubError("github_publish_unconfirmed", 502)
    if draft:
        if (result.get("head_sha") != head or result.get("draft") is not True
                or type(result.get("number")) is not int or result["number"] < 1):
            raise GitHubError("github_publish_unconfirmed", 502)
        number = result["number"]
        return {"created_pr": {"number": number, "url": f"https://github.com/{record['repository']}/pull/{number}"}}
    if result.get("branch") != current or result.get("sha") != head:
        raise GitHubError("github_publish_unconfirmed", 502)
    project_git.run_git(repo, ["update-ref", _ref(record, current), head])
    if current in record.get("upstreams", {}):
        del record["upstreams"][current]
        _store(repo, record)
    return {"published": {"branch": current, "sha": head}}


def action(root, project_id, payload):
    op = payload.get("action")
    with project_git.lock_project(root, project_id) as repo:
        project_git.require_repo(repo)
        record = _load(repo)
        if "expected_repository" not in payload or payload["expected_repository"] != (record or {}).get("repository"):
            raise GitHubError("github_connection_changed", 409)
        if op == "github_connect":
            slug = _slug(payload.get("repository"))
            if record and record["repository"].lower() != slug.lower():
                raise GitHubError("github_disconnect_first", 409)
            record = _refresh(repo, project_id, record or {"repository": slug})
        elif not record:
            raise GitHubError("github_not_connected", 409)
        elif op == "github_disconnect":
            (repo / ".git" / _BINDING).unlink()
            record = None
        elif op == "github_refresh":
            record = _refresh(repo, project_id, record)
        elif op in ("github_fetch", "github_pull"):
            _sync(repo, project_id, record, payload)
        elif op in ("github_push", "github_draft_pr"):
            proof = _publish(repo, project_id, record, payload)
            return {**_snapshot(repo, record), **proof}
        else:
            raise GitHubError("invalid_github_action")
        return _snapshot(repo, record)
