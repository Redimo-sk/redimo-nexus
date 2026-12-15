# SPDX-License-Identifier: AGPL-3.0-only
"""Owner's project repository routes. Browser requests never determine filesystem roots."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import parse_qs

from maria_owner import DatabaseUnavailable, InactiveOwner, require_active_owner
import project_git
import project_github
import release_source


ROOT = Path("/var/lib/redimo-nexus-repositories")
PROVENANCE = Path("/etc/redimo-nexus/release-sources")
MAX_BODY = 720 * 1024


def release_info(source, provenance=PROVENANCE):
    digest = hashlib.sha256((source / "SHA256SUMS").read_bytes()).hexdigest()
    result = {"source": "/source", "manifest": digest,
              "version": (source / "VERSION").read_text(encoding="utf-8").strip()}
    # The release manager supplies this separately from the ZIP: a commit cannot include its own hash.
    try:
        record = json.loads((provenance / (digest + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return result
    if isinstance(record, dict) and record.get("manifest") == digest and re.fullmatch(
            "[0-9a-f]{40}", str(record.get("commit", ""))):
        result["commit"] = record["commit"]
        # A3: the public history comes from this installation's verified provenance, never from a fixed address.
        repository = record.get("repository")
        if isinstance(repository, str) and release_source.REPOSITORY.fullmatch(repository):
            result["history_url"] = repository + "/commits"
            result["github_url"] = repository + "/commit/" + record["commit"]
    return result


def projects(store, project_id=None):
    with store.cursor() as cur:
        require_active_owner(cur)
        query = "SELECT id,label,thread_id FROM owner_console_organization WHERE kind='project'"
        if project_id is None:
            cur.execute(query + " ORDER BY label,id,thread_id")
        else:
            cur.execute(query + " AND id=%s ORDER BY thread_id", (str(project_id),))
        found = {}
        for row in cur.fetchall():
            ident = int(row["id"])
            item = found.setdefault(ident, {"id": ident, "name": row["label"], "threads": []})
            if row["thread_id"] is not None and row["thread_id"] not in item["threads"]:
                item["threads"].append(int(row["thread_id"]))
        return list(found.values())


def handle(handler, method, store, source, root=ROOT):
    def reply(status, value):
        return handler.respond(status, json.dumps(value, ensure_ascii=True).encode("ascii"))

    try:
        if method == "GET":
            query = parse_qs(handler.path.partition("?")[2], keep_blank_values=True, strict_parsing=True)
            if not query:
                return reply(200, {"projects": projects(store), "release": release_info(source)})
            if set(query) != {"project"} or len(query["project"]) != 1 or not re.fullmatch(
                    "[1-9][0-9]{0,18}", query["project"][0]):
                raise ValueError()
            ident = int(query["project"][0])
        else:
            sizes = handler.headers.get_all("Content-Length", [])
            if handler.path != "/project-repository" or handler.headers.get_content_type() != "application/json" or (
                    "Transfer-Encoding" in handler.headers or len(sizes) != 1 or not sizes[0].isdecimal()):
                raise ValueError()
            size = int(sizes[0])
            if not 1 <= size <= MAX_BODY:
                return reply(413, {"error": "repository_request_too_large"})
            payload = json.loads(handler.rfile.read(size))
            if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
                raise ValueError()
            ident = payload.pop("project", None)
            if size > 32768 and payload["action"] not in ("add_file", "update_file"):
                return reply(413, {"error": "repository_request_too_large"})
        if type(ident) is not int or not 1 <= ident <= 2**63 - 1:
            raise ValueError()
        scopes = projects(store, ident)
        if not scopes:
            return reply(404, {"error": "repository_project_unavailable"})
        if method == "GET":
            with project_git.lock_project(root, ident) as repo:
                git = project_git.summary(repo)
                github = project_github.overview_locked(repo, git["initialized"])
            return reply(200, {"project": scopes[0], "git": git, "github": github})
        if payload["action"].startswith("github_"):
            return reply(200, {"project": scopes[0], "github": project_github.action(root, ident, payload)})
        return reply(200, {"project": scopes[0], "git": project_git.action(root, ident, payload)})
    except InactiveOwner:
        return reply(403, {"error": "personal_owner_required"})
    except (project_git.ProjectGitError, project_github.GitHubError) as exc:
        return reply(exc.status, {"error": exc.code})
    except (ValueError, KeyError, TypeError, RecursionError, UnicodeError):
        return reply(400, {"error": "invalid_repository_request"})
    except (OSError, DatabaseUnavailable):
        return reply(503, {"error": "repository_unavailable"})
