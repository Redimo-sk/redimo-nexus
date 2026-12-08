# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Offline GitHub contract with actual Git pack import, refs and worktree changes."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import project_git
import project_github as hub

REAL_POPEN = subprocess.Popen


class ProjectGithubTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "projects"
        self.root.mkdir()
        self.pid = 14
        self.repo = self.root / str(self.pid)
        with project_git.lock_project(self.root, self.pid) as workspace:
            project_git.initialize(workspace)
        self.source = self.base / "test-upstream"
        self.source.mkdir()
        self.git("init", "--quiet", "--template=", "-b", "main")
        self.sha = self.commit("README.md", "one")
        self.slug = "sample/repo"
        self.permit = True
        self.publish_result = None
        self.pr_args = None
        self.repo_id = 7
        self.default_branch = "main"
        self.broker_mock = self.enter_patch("_broker", side_effect=self.broker)
        self.http = self.enter_patch("_github", side_effect=AssertionError("unexpected external request"))

    def enter_patch(self, name, **kwargs):
        mock = patch.object(hub, name, **kwargs)
        self.addCleanup(mock.stop)
        return mock.start()

    def git(self, *args, data=None):
        return subprocess.run(["git", "-c", "user.email=qa@invalid.example", "-c", "user.name=QA",
                               "-c", "commit.gpgsign=false", "-c", "core.hooksPath=" + str(self.base / "nohooks"),
                               *args], input=data, capture_output=True, check=True, cwd=self.source).stdout

    def commit(self, file, content):
        (self.source / file).write_text(content, encoding="utf-8")
        self.git("add", "--", file)
        self.git("commit", "-qm", content)
        return self.git("rev-parse", "HEAD").decode().strip()

    def broker(self, pid, slug, action, args):
        self.assertEqual((pid, slug), (14, "sample/repo"))
        if not self.permit:
            return None
        if action == "inspect":
            return {"repository": slug, "repository_id": self.repo_id, "private": True,
                    "default_branch": self.default_branch, "permissions": {k: True for k in ("read", "fetch", "publish", "draft_pr")},
                    "pull_requests": [{"number": 2, "title": "QA change", "draft": True}]}
        if action == "fetch":
            pack = self.git("pack-objects", "--stdout", "--revs", data=(self.sha + "\n").encode())
            return {"repository_id": self.repo_id, "branch": args["branch"], "sha": self.sha,
                    "pack": base64.b64encode(pack).decode()}
        if action == "publish":
            return self.publish_result if self.publish_result is not None else {
                "repository_id": self.repo_id, "branch": args["branch"], "sha": args["sha"]}
        if action == "draft_pr":
            self.pr_args = args
            return {"repository_id": self.repo_id, "number": 5, "draft": True, "head_sha": args["sha"]}
        raise AssertionError(action)

    def act(self, action, **fields):
        prior = hub.overview(self.root, self.pid)
        git = project_git.overview(self.root, self.pid)
        data = {"action": action, "expected_repository": prior["repository"], "expected_branch": git["branch"],
                "expected_head": git["head"], "revision": git["revision"], **fields}
        return hub.action(self.root, self.pid, data)

    def connect(self):
        return self.act("github_connect", repository=self.slug)

    def test_bad_cache_returns_no_partial_references_and_cannot_rebind(self):
        self.connect()
        binding = self.repo / ".git" / hub._BINDING
        valid = binding.read_bytes()
        for field in ({"state":"fixture_detail"}, {"permissions":{"fetch":"false"}},
                      {"broker":False}, {"upstreams":[]}, {"pull_requests":[{"number":1}]},
                      {"default_branch":31}, {"repository_id":None}, {"updated_at":"fixture detail"}):
            with self.subTest(field=field):
                damaged = json.dumps({**json.loads(valid), **field}).encode()
                binding.write_bytes(damaged)
                self.broker_mock.reset_mock()
                state = hub.overview(self.root, self.pid)
                self.assertEqual((state["state"], state["connected"], state["error"]),
                                 ("unavailable", None, "github_binding_unavailable"))
                self.assertFalse(any(state["capabilities"].values()))
                self.assertIsNone(state["url"])
                self.assertEqual(state["pull_requests"], [])
                for op in ("github_connect", "github_refresh", "github_push", "github_disconnect"):
                    with self.assertRaisesRegex(hub.GitHubError, "^github_binding_unavailable$"):
                        hub.action(self.root, self.pid, {"action":op, "repository":self.slug, "expected_repository":self.slug})
                self.assertEqual(binding.read_bytes(), damaged)
                self.broker_mock.assert_not_called()
                self.http.assert_not_called()
        binding.write_bytes(valid)
        self.assertEqual(hub.overview(self.root, self.pid)["state"], "private")

    def test_private_flow(self):
        state = self.connect()
        self.assertEqual(state["state"], "private")
        self.assertEqual(state["pull_requests"][0]["url"], "https://github.com/sample/repo/pull/2")
        self.assertFalse(state["capabilities"]["push"])
        self.act("github_fetch")
        self.assertFalse((self.repo / "README.md").exists())
        state = self.act("github_pull")
        self.assertEqual((self.repo / "README.md").read_text(), "one")
        self.assertEqual((state["ahead"], state["behind"]), (0, 0))
        old = self.sha
        self.sha = self.commit("README.md", "two")
        state = self.act("github_fetch")
        self.assertEqual((state["ahead"], state["behind"]), (0, 1))
        with self.assertRaisesRegex(hub.GitHubError, "github_local_state_changed"):
            self.act("github_pull", expected_head="0"*40)
        self.assertEqual(project_git.identity(self.repo)[1], old)
        self.act("github_pull")
        self.assertEqual((self.repo / "README.md").read_text(), "two")
        published = self.act("github_push")
        self.assertEqual(published["published"], {"branch": "main", "sha": self.sha})
        project_git.run_git(self.repo, ["switch", "-c", "feature/readme"])
        state = self.act("github_draft_pr", base="main", title="Add details", body="")
        self.assertEqual(state["created_pr"], {"number": 5, "url": "https://github.com/sample/repo/pull/5"})
        self.assertEqual(self.pr_args["sha"], self.sha)
        self.assertEqual(self.pr_args["head"], "feature/readme")
        self.assertTrue(self.act("github_disconnect")["state"] == "disconnected")
        self.assertEqual(project_git.identity(self.repo)[1], self.sha)

    def test_private_overview_without_pr_permission(self):
        state = self.connect()
        self.assertTrue(state["capabilities"]["list_pr"])
        self.assertTrue(state["pull_requests"])
        def contents_only(pid, slug, action, args):
            row = self.broker(pid, slug, action, args)
            if action == "inspect":
                # Even an inconsistent/cached PR entry must disappear on downgrade.
                row["permissions"].update(list_pr=False, draft_pr=False)
            return row
        self.broker_mock.side_effect = contents_only
        state = self.act("github_refresh")
        for snapshot in (state, hub.overview(self.root, self.pid)):
            self.assertEqual(snapshot["state"], "private")
            self.assertTrue(snapshot["capabilities"]["fetch"])
            self.assertFalse(snapshot["capabilities"]["list_pr"])
            self.assertFalse(snapshot["capabilities"]["draft_pr"])
            self.assertEqual(snapshot["pull_requests"], [])
        self.act("github_fetch")
        state = self.act("github_pull")
        self.assertTrue(state["capabilities"]["push"])
        self.assertEqual(self.act("github_push")["published"]["sha"], self.sha)
        self.http.assert_not_called()

    def test_optional_private_pr_failure_and_recovery(self):
        self.connect()
        self.act("github_fetch")
        self.act("github_pull")
        def partial(pid, slug, action, args):
            response = self.broker(pid, slug, action, args)
            if action == "inspect":
                response["pull_requests_error"] = "github_remote_unavailable"
                response["permissions"]["list_pr"] = True
            return response
        self.broker_mock.side_effect = partial
        state = self.act("github_refresh")
        for view in (state, hub.overview(self.root, self.pid)):
            self.assertEqual(view["state"], "private")
            self.assertTrue(view["capabilities"]["list_pr"])
            self.assertTrue(view["capabilities"]["push"])
            self.assertFalse(view["capabilities"]["draft_pr"])
            self.assertEqual(view["pull_requests"], [])
            self.assertEqual(view["pull_requests_error"], "github_remote_unavailable")
        self.broker_mock.side_effect = self.broker
        recovered = self.act("github_refresh")
        self.assertIsNone(recovered["pull_requests_error"])
        self.assertTrue(recovered["pull_requests"])
        self.http.assert_not_called()

    def test_public_read_and_private_link(self):
        self.permit = False
        def metadata(path):
            if "/pulls?" in path:
                return [{"number": 91, "title": "Fix", "draft": False, "html_url": "https://unsafe.invalid"}]
            return {"full_name": "sample/repo", "private": False, "id": 7, "default_branch": "main", "size": 20}
        self.http.side_effect = metadata
        state = self.connect()
        self.assertTrue(state["capabilities"]["fetch"])
        self.assertTrue(state["capabilities"]["list_pr"])
        self.assertFalse(state["capabilities"]["push"])
        self.assertFalse(state["capabilities"]["draft_pr"])
        self.assertTrue(state["pull_requests"][0]["url"].endswith("github.com/sample/repo/pull/91"))
        self.http.reset_mock()
        hub.overview(self.root, self.pid)
        self.http.assert_not_called()
        self.http.side_effect = hub.GitHubError("private_or_missing", 404)
        state = self.act("github_refresh")
        self.assertEqual(state["state"], "private_or_missing")
        self.assertEqual(state["url"], "https://github.com/sample/repo")
        self.assertEqual(state["pull_requests"], [])
        self.assertFalse(any(state["capabilities"].values()))

    def test_unborn_branch_tracks_default_until_published(self):
        self.default_branch = "trunk"
        self.connect()
        self.act("github_pull")
        self.sha = self.commit("README.md", "updated trunk")
        state = self.act("github_pull")
        self.assertEqual((state["behind"], state["ahead"]), (0, 0))
        fetches = [call.args[3]["branch"] for call in self.broker_mock.call_args_list if call.args[2] == "fetch"]
        self.assertEqual(fetches, ["trunk", "trunk"])
        self.act("github_push")
        self.act("github_fetch")
        self.assertEqual(self.broker_mock.call_args.args[3]["branch"], "main")

    @unittest.skipUnless(sys.platform == "linux", "bounded public transport is deployed on Linux")
    def test_public_transfer_bounded_before_import(self):
        self.permit = False
        meta = {"full_name": self.slug, "private": False, "id": 7, "default_branch": "main", "size": 20}
        def metadata(path):
            if "/pulls?" in path:
                return []
            if "/git/ref/" in path:
                return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": self.sha}}
            return meta
        self.http.side_effect = metadata
        target = "https://github.com/" + self.slug + ".git"
        def transport(command, **kwargs):
            if target in command:
                self.assertEqual(command[0], "/usr/bin/prlimit")
                self.assertIn(f"--fsize={hub._MAX_PACK}:{hub._MAX_PACK}", command)
                self.assertNotEqual(Path(kwargs["cwd"]), self.repo)
                self.assertNotIn("NEXUS_GIT_HTTP_AUTH", kwargs["env"])
                command = [str(self.source) if arg == target else arg for arg in command]
                kwargs["env"] = {**kwargs["env"], "GIT_ALLOW_PROTOCOL": "file"}
            return REAL_POPEN(command, **kwargs)
        with patch.object(subprocess, "Popen", side_effect=transport):
            self.connect()
            self.act("github_pull")
            self.assertEqual((self.repo / "README.md").read_text(), "one")
            old = self.sha
            (self.source / "data.bin").write_bytes(os.urandom(128 * 1024))
            self.git("add", "data.bin")
            self.git("commit", "-qm", "test pack size")
            self.sha = self.git("rev-parse", "HEAD").decode().strip()
            with patch.object(hub, "_MAX_PACK", 32768):
                with self.assertRaisesRegex(hub.GitHubError, "github_bounded_fetch_failed|github_pack_limit"):
                    self.act("github_pull")
            self.assertFalse((self.repo / "data.bin").exists())
            self.assertEqual(project_git.identity(self.repo)[1], old)
            code, _ = project_git.run_git(self.repo, ["cat-file", "-e", self.sha], ok=(0, 1))
            self.assertEqual(code, 1)
            meta["size"] = hub._MAX_REPOSITORY_KIB + 1
            with self.assertRaisesRegex(hub.GitHubError, "github_repository_size_limit"):
                self.act("github_fetch")
            limited = self.act("github_refresh")
            self.assertTrue(limited["fetch_limited"])
            self.assertFalse(limited["capabilities"]["fetch"])

    def test_binding_and_credential_boundaries(self):
        for value in ("https://gitlab.com/user/repo", "https://user:pw@github.com/org/a",
                      "org/../name", "org/name?token=redacted", "user/repo#frag", "org/repo\\folder"):
            with self.subTest(value=value), self.assertRaisesRegex(hub.GitHubError, "invalid_github_repository"):
                self.act("github_connect", repository=value)
        self.assertFalse(self.broker_mock.called)
        self.connect()
        with self.assertRaisesRegex(hub.GitHubError, "github_connection_changed"):
            self.act("github_disconnect", expected_repository="other/repo")
        self.repo_id += 1
        self.assertEqual(self.act("github_refresh")["state"], "repository_changed")
        self.permit = False
        self.assertEqual(self.act("github_refresh")["state"], "github_read_authorization_required")
        self.http.assert_not_called()

    def test_dirty_and_unconfirmed_publication(self):
        self.connect()
        self.act("github_pull")
        (self.repo / "README.md").write_text("unsaved")
        self.sha = self.commit("README.md", "remote update")
        with self.assertRaisesRegex(hub.GitHubError, "github_worktree_dirty"):
            self.act("github_pull")
        self.assertEqual((self.repo / "README.md").read_text(), "unsaved")
        self.publish_result = {"repository_id": 7, "branch": "main", "sha": "c" * 40}
        with self.assertRaisesRegex(hub.GitHubError, "github_publish_unconfirmed"):
            self.act("github_push")
        self.permit = False
        with self.assertRaisesRegex(hub.GitHubError, "github_write_authorization_required"):
            self.act("github_push")
        self.http.assert_not_called()

    def test_divergence_and_invalid_pack(self):
        self.connect()
        self.act("github_pull")
        (self.repo / "local.md").write_text("local")
        project_git.run_git(self.repo, ["add", "--", "local.md"])
        project_git.run_git(self.repo, ["-c", "user.name=QA", "-c", "user.email=qa@invalid.example",
                                         "commit", "-qm", "local"])
        local = project_git.identity(self.repo)[1]
        self.sha = self.commit("README.md", "independent upstream change")
        with self.assertRaisesRegex(hub.GitHubError, "github_not_fast_forward"):
            self.act("github_pull")
        self.assertEqual(project_git.identity(self.repo)[1], local)
        self.broker_mock.side_effect = lambda *args: {"repository_id": 7, "branch": "main",
                                        "sha": self.sha, "pack": "broken"}
        with self.assertRaisesRegex(hub.GitHubError, "github_invalid_pack"):
            self.act("github_fetch")
        self.assertEqual(project_git.identity(self.repo)[1], local)


if __name__ == "__main__":
    unittest.main()
