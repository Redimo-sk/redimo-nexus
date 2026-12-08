# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""One GitHub App operation on a project-scoped, pre-authorized Unix socket."""
import base64
import contextlib
import http.client
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlencode
import uuid

# These are installation paths, never fields in a user request. Linux production
# loads this file with -I, so add only its immutable release directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from project_github import _branch, _slug, _SHA, _MAX_PACK

POLICIES = Path("/etc/redimo-nexus/github-projects")
SCRATCH = Path("/run/redimo-nexus-github-work")
CENTRAL_LEASES = Path("/run/redimo-nexus-github-credentials")
MAX_REQUEST = 32 * 1024
PERMISSIONS = {"read", "fetch", "publish", "list_pr", "draft_pr"}


class Failure(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise Failure(code)


def duplicates(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "github_invalid_record")
        obj[key] = value
    return obj


def safe_config(path, directory):
    info = path.lstat()
    require(info.st_uid == 0 and not info.st_mode & 0o022 and
            (stat.S_ISDIR(info.st_mode) if directory else
             stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= 8192),
            "github_unsafe_project_policy")


def read_policy(project, slug):
    path = POLICIES / f"{project}.json"
    try:
        for directory in [*reversed(POLICIES.parents), POLICIES]:
            safe_config(directory, True)
        safe_config(path, False)
        data = json.loads(path.read_bytes(), object_pairs_hook=duplicates)
    except FileNotFoundError:
        return None
    require(isinstance(data, dict), "github_invalid_project_policy")
    approved = data.get("repository")
    require(isinstance(approved, str) and _slug(approved) == approved, "github_invalid_project_policy")
    if approved.lower() != slug.lower():
        return None
    validate_credential_ref(data)
    perms = data.get("permissions")
    require(type(data.get("repository_id")) is int and data["repository_id"] > 0 and isinstance(perms, list)
            and all(isinstance(p, str) and p in PERMISSIONS for p in perms) and "read" in perms,
            "github_invalid_project_policy")
    return data


def canonical_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def validate_credential_ref(policy):
    require(len({"vault_ref", "central_lease_id"}.intersection(policy)) == 1, "github_invalid_project_policy")
    if "central_lease_id" in policy:
        require(canonical_uuid(policy["central_lease_id"]), "github_invalid_project_policy")
    else:
        ref = policy["vault_ref"]
        fields = ref.split(":") if isinstance(ref, str) else []
        require(len(fields) == 6 and fields[0] == "bao" and fields[2:5] == ["nxv-github", "github", "installation"]
                and all(canonical_uuid(fields[i]) for i in (1, 5)), "github_invalid_project_policy")


def tmpfs(fd):
    # Compare the fd's kernel mount ID, including any file-specific bind mount.
    info = Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="ascii")
    mount_id = re.search(r"^mnt_id:\s*(\d+)$", info, re.MULTILINE)
    if not mount_id:
        return False
    with Path("/proc/self/mountinfo").open("rb") as stream:
        for line in stream:
            if line.split(b" ", 1)[0] == mount_id[1].encode():
                return line.partition(b" - ")[2].split(b" ", 1)[0] == b"tmpfs"
    return False


def central_lease(lease_id, project, repo_id):
    import pwd
    require(canonical_uuid(lease_id) and os.geteuid() != 0
            and pwd.getpwuid(os.geteuid()).pw_name == "nxv-github", "github_unsafe_central_lease")
    with contextlib.ExitStack() as stack:
        dfd = os.open(CENTRAL_LEASES, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        stack.callback(os.close, dfd)
        directory = os.fstat(dfd)
        require(directory.st_uid == 0 and not directory.st_mode & 0o022 and tmpfs(dfd), "github_unsafe_central_lease")
        fd = os.open(lease_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        with os.fdopen(fd, "rb") as handle:
            st = os.fstat(fd)
            require(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o600
                    and st.st_nlink == 1 and 0 < st.st_size <= 8192 and tmpfs(fd), "github_unsafe_central_lease")
            raw = handle.read(8193)
    require(len(raw) <= 8192, "github_unsafe_central_lease")
    lease_doc = json.loads(raw, object_pairs_hook=duplicates)
    require(isinstance(lease_doc, dict) and set(lease_doc) == {"project", "repository_id", "issued_at", "expires_at", "token"}
            and type(lease_doc["project"]) is int and lease_doc["project"] == project
            and type(lease_doc["repository_id"]) is int and lease_doc["repository_id"] == repo_id,
            "github_central_lease_scope_mismatch")
    now = time.time()
    issued, expiry = lease_doc["issued_at"], lease_doc["expires_at"]
    require(type(issued) is int and type(expiry) is int and issued <= now < expiry and 0 < expiry - issued <= 900,
            "github_central_lease_expired")
    return lease_doc["token"]


def lease(policy, project):
    try:
        if "central_lease_id" in policy:
            token = central_lease(policy["central_lease_id"], project, policy["repository_id"])
        else:
            import local_vault
            token = local_vault.read_lease(policy["vault_ref"])
    except Failure:
        raise
    except Exception as exc:
        raise Failure("github_vault_lease_unavailable") from exc
    require(isinstance(token, str) and 10 <= len(token) <= 4096 and re.fullmatch(r"[A-Za-z0-9_.~+/\-]+=*", token),
            "github_vault_lease_unavailable")
    return token


class Remote(Failure):
    def __init__(self, status):
        self.status = status
        code = {401: "github_authentication_required", 403: "github_remote_forbidden",
                404: "github_remote_not_found", 422: "github_remote_conflict",
                429: "github_rate_limited"}.get(status, "github_remote_unavailable")
        super().__init__(code)


def api(token, path, *, payload=None):
    client = http.client.HTTPSConnection("api.github.com", timeout=7)
    try:
        headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                   "User-Agent": "Redimo-Nexus", "X-GitHub-Api-Version": "2022-11-28"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode()
        client.request("GET" if payload is None else "POST", path, body=body, headers=headers)
        answer = client.getresponse()
        if answer.status not in (200, 201):
            raise Remote(answer.status)
        raw = answer.read(1024 * 1024 + 1)
        require(len(raw) <= 1024 * 1024, "github_invalid_api_response")
        return json.loads(raw)
    except (OSError, http.client.HTTPException) as exc:
        raise Remote(503) from exc
    finally:
        client.close()


def identity(token, policy):
    # Enforce an installation-scoped token restricted to just this repository,
    # including on a transfer/rename before a credential is used with Git.
    found = api(token, "/installation/repositories?per_page=2")
    require(isinstance(found, dict) and found.get("total_count") == 1, "github_repository_scope_mismatch")
    items = found.get("repositories")
    require(isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict),
            "github_repository_scope_mismatch")
    entry = items[0]
    require(type(entry.get("id")) is int and entry["id"] == policy["repository_id"]
            and isinstance(entry.get("full_name"), str)
            and entry["full_name"].lower() == policy["repository"].lower()
            and type(entry.get("private")) is bool, "github_repository_scope_mismatch")
    _branch(entry.get("default_branch"))
    return entry


def tip(token, slug, branch):
    value = api(token, "/repos/" + slug + "/git/ref/heads/" + quote(branch, safe="/"))
    obj = value.get("object") if isinstance(value, dict) else None
    require(isinstance(obj, dict) and value.get("ref") == "refs/heads/" + branch and obj.get("type") == "commit"
            and isinstance(obj.get("sha"), str) and _SHA.fullmatch(obj["sha"]), "github_invalid_api_response")
    return obj["sha"]


def mirror_directory(policy):
    raw = policy.get("approved_mirror")
    require(isinstance(raw, str) and raw and "\x00" not in raw and "\n" not in raw
            and os.pathsep not in raw, "github_approved_mirror_required")
    mirror = Path(raw)
    require(mirror.is_absolute() and mirror == mirror.resolve(strict=True) and mirror.is_dir()
            and (mirror / "HEAD").is_file() and (mirror / "objects").is_dir()
            and (mirror / "objects").resolve() == mirror / "objects", "github_approved_mirror_required")
    return mirror


def git(repo, args, *, token=None, objects=None, data=None, output_limit=4096):
    env = {"PATH": os.defpath, "HOME": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": "https" if token else "", "LC_ALL": "C"}
    # The Windows branch is used in the offline test workshop only.
    if os.name == "nt":
        env.update({k: os.environ[k] for k in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ})
    command = ["git", "--no-pager", "-c", "core.hooksPath=" + os.devnull, "-c", "credential.helper=",
               "-c", "http.followRedirects=false", "-c", "http.proxy=", "-c", "gc.auto=0",
               "-c", "http.lowSpeedLimit=1024", "-c", "http.lowSpeedTime=8"]
    if token:
        auth = base64.b64encode(("x-access-token:" + token).encode()).decode("ascii")
        env["NEXUS_GIT_HTTP_AUTH"] = "Authorization: Basic " + auth
        command.append("--config-env=http.https://github.com/.extraHeader=NEXUS_GIT_HTTP_AUTH")
    if objects is not None:
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(objects)
    if os.name == "posix":
        import resource

        def restrict_files():
            hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
            cap = _MAX_PACK if hard == resource.RLIM_INFINITY else min(_MAX_PACK, hard)
            resource.setrlimit(resource.RLIMIT_FSIZE, (cap, hard))
    else:
        restrict_files = None
    # stdout goes to a private tmpfs file with RLIMIT_FSIZE. A large pack must
    # never allocate unbounded worker memory or reach the console partially.
    try:
        with tempfile.TemporaryFile(dir=SCRATCH) as out:
            result = subprocess.run(command + args, cwd=repo, env=env, input=data, stdin=None if data is not None
                                    else subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                                    preexec_fn=restrict_files, timeout=30, check=False)
            require(result.returncode == 0, "github_git_operation_failed")
            require(out.tell() <= output_limit, "github_pack_limit")
            out.seek(0)
            return out.read(output_limit + 1)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise Failure("github_git_unavailable") from exc


@contextlib.contextmanager
def temporary_bare():
    with tempfile.TemporaryDirectory(dir=SCRATCH, prefix="git-") as work:
        directory = Path(work)
        git(directory, ["init", "--quiet", "--bare", "--template=", "--initial-branch=main", "."])
        yield directory


def fetch_pack(token, policy, branch):
    slug = policy["repository"]
    sha = tip(token, slug, branch)
    with temporary_bare() as work:
        git(work, ["-c", "fetch.unpackLimit=1", "fetch", "--no-tags", "--no-recurse-submodules",
                   "--no-write-fetch-head", "--no-auto-maintenance", "https://github.com/" + slug + ".git", sha],
            token=token)
        pack = git(work, ["pack-objects", "--stdout", "--revs"], data=(sha + "\n").encode(),
                   output_limit=_MAX_PACK)
    require(len(pack) >= 32 and pack.startswith(b"PACK"), "github_invalid_pack")
    return {"branch": branch, "repository_id": policy["repository_id"], "sha": sha,
            "pack": base64.b64encode(pack).decode("ascii")}


def publish(token, policy, branch, sha):
    mirror = mirror_directory(policy)
    require(git(mirror, ["rev-parse", "--is-bare-repository"]).strip() == b"true", "github_approved_mirror_required")
    ref = "refs/heads/" + branch
    require(git(mirror, ["rev-parse", "--verify", ref]).strip() == sha.encode()
            and git(mirror, ["cat-file", "-t", sha]).strip() == b"commit", "github_commit_not_approved")
    # Push ONLY the selected immutable object from the gateway's accepted bare
    # store. Network commands in this clean repository never load mirror config.
    with temporary_bare() as work:
        git(work, ["push", "--porcelain", "--no-verify", "--no-follow-tags",
                   "https://github.com/" + policy["repository"] + ".git", sha + ":" + ref],
            token=token, objects=mirror / "objects")
    require(tip(token, policy["repository"], branch) == sha, "github_publish_unconfirmed")
    return {"repository_id": policy["repository_id"], "sha": sha, "branch": branch}


def draft(token, policy, args):
    slug, rid = policy["repository"], policy["repository_id"]
    base, head, sha = _branch(args.get("base")), _branch(args.get("head")), args["sha"]
    title, body = args.get("title"), args.get("body")
    require(head != base and isinstance(title, str) and 0 < len(title.strip().encode()) <= 256
            and not any(ord(ch) < 32 for ch in title) and isinstance(body, str) and len(body.encode()) <= 5000
            and "\x00" not in body, "github_invalid_draft")
    require(tip(token, slug, head) == sha, "github_head_not_published")
    path = f"/repos/{slug}/pulls"
    query = urlencode({"state": "open", "head": slug.split("/")[0] + ":" + head, "base": base, "per_page": 2})

    def confirmation(row):
        require(isinstance(row, dict) and row.get("draft") is True and row.get("state") == "open"
                and type(row.get("number")) is int and row["number"] > 0, "github_open_pr_conflict")
        for side, branch in (("head", head), ("base", base)):
            endpoint = row.get(side) or {}
            require(isinstance(endpoint, dict) and endpoint.get("ref") == branch
                    and (endpoint.get("repo") or {}).get("id") == rid, "github_open_pr_conflict")
        require(row["head"].get("sha") == sha, "github_head_not_published")
        return {"repository_id": rid, "head_sha": sha, "draft": True, "number": row["number"]}

    def existing():
        rows = api(token, path + "?" + query)
        require(isinstance(rows, list) and len(rows) <= 1, "github_open_pr_conflict")
        return confirmation(rows[0]) if rows else None

    prior = existing()
    if prior:
        return prior
    try:
        return confirmation(api(token, path, payload={"base": base, "head": head, "title": title,
                                                      "body": body, "draft": True}))
    except Remote as exc:
        # A concurrent creation or lost response can already have created it.
        if exc.status in (422, 503):
            prior = existing()
            if prior:
                return prior
        raise


def perform(request):
    require(isinstance(request, dict) and set(request) == {"project", "repository", "action", "arguments"},
            "github_invalid_request")
    pid, slug, action, args = (request[key] for key in ("project", "repository", "action", "arguments"))
    require(type(pid) is int and 1 <= pid <= 2**63 - 1 and _slug(slug) == slug and isinstance(args, dict)
            and isinstance(action, str) and action in ("inspect", "fetch", "publish", "draft_pr"), "github_invalid_request")
    policy = read_policy(pid, slug)
    if policy is None:
        return None
    permissions = policy["permissions"]
    require(("read" if action == "inspect" else action) in permissions, "github_operation_not_granted")
    allowed = {"inspect": set(), "fetch": {"branch"}, "publish": {"branch", "sha", "repository_id"},
               "draft_pr": {"base", "head", "sha", "title", "body", "repository_id"}}
    require(set(args) == allowed[action], "github_invalid_request")
    if action in ("publish", "draft_pr"):
        require(type(args["repository_id"]) is int and args["repository_id"] == policy["repository_id"]
                and isinstance(args["sha"], str) and _SHA.fullmatch(args["sha"]), "github_repository_scope_mismatch")
    token = lease(policy, pid)
    row = identity(token, policy)
    if action == "inspect":
        caps = {p: p in permissions for p in PERMISSIONS}
        caps["publish"] = caps["publish"] and bool(policy.get("approved_mirror"))
        # A draft grant already requires PR read for retry/deduplication. Contents-only
        # installations can inspect their repository without contacting the PR endpoint.
        caps["list_pr"] = caps["list_pr"] or caps["draft_pr"]
        result = {"repository": row["full_name"], "repository_id": row["id"], "default_branch": row["default_branch"],
                  "private": row["private"], "permissions": caps, "pull_requests": []}
        if caps["list_pr"]:
            try:
                items = api(token, "/repos/" + slug + "/pulls?state=open&per_page=20&sort=updated")
            except Remote as exc:
                if exc.status not in (403, 429) and not 500 <= exc.status < 600:
                    raise
                # Identity was verified separately. Mark this list unreadable and
                # do not offer drafts in this snapshot.
                result["pull_requests_error"] = str(exc)
                caps["draft_pr"] = False
                return result
            require(isinstance(items, list), "github_invalid_api_response")
            for item in items[:20]:
                require(isinstance(item, dict) and type(item.get("number")) is int and item["number"] > 0
                        and isinstance(item.get("title"), str) and type(item.get("draft")) is bool,
                        "github_invalid_api_response")
                result["pull_requests"].append({"number": item["number"], "title": item["title"][:300], "draft": item["draft"]})
        return result
    if action == "fetch":
        return fetch_pack(token, policy, _branch(args["branch"]))
    if action == "publish":
        return publish(token, policy, _branch(args["branch"]), args["sha"])
    return draft(token, policy, args)


def main():
    try:
        # One newline-terminated frame, one response. No body or token is logged.
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        require(len(raw) <= MAX_REQUEST and raw.endswith(b"\n"), "github_invalid_request")
        request = json.loads(raw, object_pairs_hook=duplicates)
        answer = {"ok": True, "result": perform(request)}
    except Exception as exc:
        code = str(exc) if isinstance(exc, Failure) else "github_worker_unavailable"
        answer = {"ok": False, "error": code}
    print(json.dumps(answer, separators=(",", ":"), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
