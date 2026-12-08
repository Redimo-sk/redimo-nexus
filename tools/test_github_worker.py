# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md.
"""Offline GitHub worker tests. Only socket/API boundaries and remote URL are substituted."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from unittest.mock import patch
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import github_worker as worker

REAL_RUN = subprocess.run
SLUG = "example/workshop"
RID = 71
TOKEN = "fixture-only-never-a-real-token"


class WorkerTest(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.area = Path(area.name)
        self.scratch = self.area / "scratch"
        self.scratch.mkdir()
        self.scratch_patch = patch.object(worker, "SCRATCH", self.scratch)
        self.scratch_patch.start()
        self.addCleanup(self.scratch_patch.stop)
        self.origin = self.area / "upstream.git"
        self.mirror = self.area / "approved.git"
        self.work = self.area / "workspace"
        self.work.mkdir()
        self.local(self.work, "init", "--quiet", "--template=", "-b", "main", ".")
        for bare in (self.origin, self.mirror):
            bare.mkdir()
            self.local(bare, "init", "--quiet", "--bare", "--template=", "-b", "main", ".")
        self.sha = self.commit("QA")
        self.local(self.work, "push", "-q", str(self.origin), "main:main")
        self.local(self.work, "push", "-q", str(self.mirror), "main:main")
        self.policy = {"repository": SLUG, "repository_id": RID, "vault_ref": f"bao:{uuid.uuid4()}:nxv-github:github:installation:{uuid.uuid4()}",
                       "permissions": ["read", "fetch", "publish", "draft_pr"], "approved_mirror": str(self.mirror)}
        self.ids = [{"id": RID, "full_name": SLUG, "default_branch": "main", "private": True}]
        self.pr = None
        self.create_count = 0
        self.auth_calls = []
        self.lost_reply = False
        self.mock("read_policy", side_effect=lambda pid, slug: self.policy if (pid, slug) == (3, SLUG) else None)
        self.lease = self.mock("lease", return_value=TOKEN)
        self.api = self.mock("api", side_effect=self.fake_api)
        sub = patch.object(worker.subprocess, "run", side_effect=self.transport)
        sub.start()
        self.addCleanup(sub.stop)

    @staticmethod
    def local(cwd, *args, data=None):
        result = REAL_RUN(["git", "-c", "core.hooksPath=" + os.devnull, "-c", "user.name=Test",
                           "-c", "user.email=qa@invalid.example", "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, input=data, capture_output=True, check=True)
        return result.stdout.strip()

    def commit(self, value):
        (self.work / "README.md").write_text(value)
        self.local(self.work, "add", "README.md")
        self.local(self.work, "commit", "-qm", value)
        return self.local(self.work, "rev-parse", "HEAD").decode()

    def mock(self, name, **kwargs):
        m = patch.object(worker, name, **kwargs)
        self.addCleanup(m.stop)
        return m.start()

    def transport(self, argv, **kwargs):
        target = "https://github.com/" + SLUG + ".git"
        self.assertNotIn(TOKEN, " ".join(argv))
        if target in argv:
            env = dict(kwargs["env"])
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(env["NEXUS_GIT_HTTP_AUTH"], "Authorization: Basic " +
                             base64.b64encode(("x-access-token:" + TOKEN).encode()).decode())
            self.assertNotIn(env["NEXUS_GIT_HTTP_AUTH"], argv)
            self.auth_calls.append("push" if "push" in argv else "fetch")
            argv = [str(self.origin) if arg == target else arg for arg in argv]
            env["GIT_ALLOW_PROTOCOL"] = "file"
            kwargs["env"] = env
        else:
            self.assertNotIn("NEXUS_GIT_HTTP_AUTH", kwargs["env"])
        return REAL_RUN(argv, **kwargs)

    def fake_api(self, token, path, *, payload=None):
        self.assertEqual(token, TOKEN)
        if path.startswith("/installation/repositories?"):
            return {"total_count": len(self.ids), "repositories": self.ids}
        self.assertTrue(path.startswith("/repos/" + SLUG + "/"))
        if "/git/ref/heads/" in path:
            branch = unquote(path.split("/git/ref/heads/")[1])
            sha = self.local(self.origin, "rev-parse", "refs/heads/" + branch).decode()
            return {"ref": "refs/heads/" + branch, "object": {"type": "commit", "sha": sha}}
        if "/pulls?" in path:
            return [self.pr] if self.pr is not None else []
        if path.endswith("/pulls") and payload:
            self.create_count += 1
            self.assertIs(payload["draft"], True)
            self.pr = {"state": "open", "draft": True, "title": payload["title"], "number": 10,
                       "head": {"ref": payload["head"], "sha": self.sha, "repo": {"id": RID}},
                       "base": {"ref": payload["base"], "repo": {"id": RID}}}
            if self.lost_reply:
                raise worker.Remote(503)
            return self.pr
        self.fail(path)

    def call(self, operation, args, project=3):
        return worker.perform({"action": operation, "project": project, "repository": SLUG, "arguments": args})

    def test_scoped_inspection_and_pack(self):
        self.assertIsNone(self.call("inspect", {}, project=5))
        self.lease.assert_not_called()
        view = self.call("inspect", {})
        self.assertTrue(view["private"] and view["permissions"]["publish"])
        pack = self.call("fetch", {"branch": "main"})
        self.assertEqual(pack["sha"], self.sha)
        self.local(self.work, "index-pack", "--strict", "--stdin", data=base64.b64decode(pack["pack"]))
        self.assertEqual(self.auth_calls, ["fetch"])
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertNotIn(TOKEN, json.dumps([view, pack]))

    def test_scope_and_permissions(self):
        self.policy["permissions"] = ["read"]
        with self.assertRaisesRegex(worker.Failure, "operation_not_granted"):
            self.call("publish", {"branch": "main", "repository_id": RID, "sha": self.sha})
        self.lease.assert_not_called()
        self.ids.append({"id": 99, "full_name": "someone/else"})
        with self.assertRaisesRegex(worker.Failure, "repository_scope_mismatch"):
            self.call("inspect", {})
        self.assertEqual(self.auth_calls, [])

    def test_contents_only_inspection_fetch_and_approved_publish_never_use_pr_api(self):
        self.policy["permissions"] = ["read", "fetch", "publish"]
        def contents_only(token, path, **kwargs):
            if "/pulls" in path:
                raise worker.Remote(403)
            return self.fake_api(token, path, **kwargs)
        self.api.side_effect = contents_only
        args = {"repository_id": RID, "head": "feature", "base": "main", "sha": self.sha, "title": "QA", "body": ""}
        with self.assertRaisesRegex(worker.Failure, "^github_operation_not_granted$"):
            self.call("draft_pr", args)
        self.lease.assert_not_called()
        self.api.assert_not_called()
        view = self.call("inspect", {})
        self.assertEqual((view["repository_id"], view["private"], view["default_branch"]), (RID, True, "main"))
        self.assertEqual(view["permissions"], {"read": True, "fetch": True, "publish": True, "draft_pr": False, "list_pr": False})
        self.assertEqual(view["pull_requests"], [])
        self.assertNotIn("pull_requests_error", view)
        self.assertEqual([x.args[1] for x in self.api.call_args_list], ["/installation/repositories?per_page=2"])
        pack = self.call("fetch", {"branch": "main"})
        self.assertEqual(pack["sha"], self.sha)
        self.local(self.work, "index-pack", "--strict", "--stdin", data=base64.b64decode(pack["pack"]))
        next_sha = self.commit("Accepted update")
        self.local(self.work, "push", "-q", str(self.mirror), "main:main")
        self.assertNotEqual(self.local(self.origin, "rev-parse", "main").decode(), next_sha)
        publish = {"repository_id": RID, "branch": "main", "sha": next_sha}
        self.assertEqual(self.call("publish", publish), publish)
        self.assertEqual(self.local(self.origin, "rev-parse", "main").decode(), next_sha)
        self.assertEqual(self.auth_calls, ["fetch", "push"])
        self.assertFalse(any("/pulls" in x.args[1] for x in self.api.call_args_list))

    def test_explicit_and_implicit_pr_read_distinguish_empty_list_and_upstream_failure(self):
        self.pr = {"number": 17, "draft": False, "title": "Example review"}
        pulls = "/repos/" + SLUG + "/pulls?state=open&per_page=20&sort=updated"
        for grant in ("list_pr", "draft_pr"):
            with self.subTest(grant=grant):
                self.policy["permissions"] = ["read", "fetch", "publish", grant]
                self.api.side_effect = self.fake_api
                self.api.reset_mock()
                view = self.call("inspect", {})
                self.assertEqual(view["pull_requests"], [self.pr])
                self.assertTrue(view["permissions"]["list_pr"])
                self.assertTrue(view["permissions"]["fetch"] and view["permissions"]["publish"])
                self.assertIs(view["permissions"]["draft_pr"], grant == "draft_pr")
                self.assertNotIn("pull_requests_error", view)
                self.assertEqual([x.args[1] for x in self.api.call_args_list], ["/installation/repositories?per_page=2", pulls])
                for status, error in ((403, "github_remote_forbidden"), (429, "github_rate_limited"),
                                      (500, "github_remote_unavailable"), (503, "github_remote_unavailable")):
                    with self.subTest(status=status):
                        def reject_list(token, path, **kwargs):
                            if path == pulls:
                                raise worker.Remote(status)
                            return self.fake_api(token, path, **kwargs)
                        self.api.side_effect = reject_list
                        failed = self.call("inspect", {})
                        self.assertEqual(failed, {**view, "permissions":{**view["permissions"], "draft_pr":False},
                                                  "pull_requests":[], "pull_requests_error":error})
                        if status == 503 and grant == "draft_pr":
                            self.assertEqual(self.call("fetch", {"branch":"main"})["sha"], self.sha)
                self.api.side_effect = self.fake_api
                with patch.object(self, "pr", None):
                    recovered = self.call("inspect", {})
                self.assertEqual(recovered, {**view, "pull_requests":[]})
                if grant == "list_pr":
                    self.lease.reset_mock()
                    self.api.reset_mock()
                    with self.assertRaisesRegex(worker.Failure, "^github_operation_not_granted$"):
                        self.call("draft_pr", {})
                    self.lease.assert_not_called()
                    self.api.assert_not_called()

    def test_bad_authentication_and_failed_identity_are_global(self):
        for origin, status in (("list", 401), ("list", 404), ("identity", 401), ("identity", 403),
                               ("identity", 429), ("identity", 503)):
            with self.subTest(origin=origin, status=status):
                def reject(token, path, **kwargs):
                    if ((origin == "identity" and path.startswith("/installation/"))
                            or (origin == "list" and "/pulls?" in path)):
                        raise worker.Remote(status)
                    return self.fake_api(token, path, **kwargs)
                self.api.side_effect = reject
                self.api.reset_mock()
                with self.assertRaises(worker.Remote) as caught:
                    self.call("inspect", {})
                self.assertEqual(caught.exception.status, status)
                if origin == "identity":
                    self.assertEqual([x.args[1] for x in self.api.call_args_list], ["/installation/repositories?per_page=2"])

    def test_only_accepted_exact_commit_is_published(self):
        next_sha = self.commit("next")
        args = {"repository_id": RID, "branch": "main", "sha": next_sha}
        with self.assertRaisesRegex(worker.Failure, "commit_not_approved"):
            self.call("publish", args)
        self.assertEqual(self.auth_calls, [])
        self.local(self.work, "push", "-q", str(self.mirror), "main:main")
        self.assertEqual(self.call("publish", args), args)
        self.assertEqual(self.local(self.origin, "rev-parse", "refs/heads/main").decode(), next_sha)
        self.assertEqual(self.auth_calls, ["push"])
        # A value accepted in the local mirror can never rewind the remote branch.
        self.local(self.mirror, "update-ref", "refs/heads/main", self.sha)
        with self.assertRaisesRegex(worker.Failure, "git_operation_failed"):
            self.call("publish", {**args, "sha": self.sha})
        self.assertEqual(self.local(self.origin, "rev-parse", "refs/heads/main").decode(), next_sha)

    def test_retry_reuses_existing_remote_draft(self):
        self.local(self.work, "push", "-q", str(self.origin), "main:refs/heads/feature/work")
        args = {"repository_id": RID, "head": "feature/work", "base": "main", "sha": self.sha,
                "title": "QA change", "body": ""}
        self.lost_reply = True
        result = self.call("draft_pr", args)
        self.assertEqual(result["head_sha"], self.sha)
        self.assertEqual(self.call("draft_pr", args), result)
        self.assertEqual(self.create_count, 1)
        self.pr["draft"] = False
        with self.assertRaisesRegex(worker.Failure, "open_pr_conflict"):
            self.call("draft_pr", args)


class LeaseTest(unittest.TestCase):
    def test_explicit_read_only_pr_grant_is_valid_project_configuration(self):
        with tempfile.TemporaryDirectory() as area:
            path = Path(area)
            policy = {"repository": SLUG, "repository_id": RID, "central_lease_id": str(uuid.uuid4()),
                      "permissions": ["read", "list_pr"]}
            config = path / "3.json"
            config.write_text(json.dumps(policy), encoding="utf-8")
            # Only privileged ownership checks on the scratch fixture are replaced.
            with patch.object(worker, "POLICIES", path), patch.object(worker, "safe_config"):
                self.assertEqual(worker.read_policy(3, SLUG), policy)
                self.assertIsNone(worker.read_policy(3, "other/workshop"))
                for perms in (["list_pr"], ["read", "approve_pr"]):
                    config.write_text(json.dumps({**policy, "permissions": perms}), encoding="utf-8")
                    with self.assertRaisesRegex(worker.Failure, "^github_invalid_project_policy$"):
                        worker.read_policy(3, SLUG)

    def test_exactly_one_bound_credential_ref(self):
        ref = f"bao:{uuid.uuid4()}:nxv-github:github:installation:{uuid.uuid4()}"
        value = str(uuid.uuid4())
        worker.validate_credential_ref({"vault_ref": ref})
        worker.validate_credential_ref({"central_lease_id": value})
        for policy in ({}, {"vault_ref": ref, "central_lease_id": value}, {"central_lease_id": "../lease"},
                       {"vault_ref": ref.replace("nxv-github", "nexus-console")}, {"vault_ref": "raw"}):
            with self.subTest(policy_keys=list(policy)), self.assertRaisesRegex(worker.Failure, "invalid_project_policy"):
                worker.validate_credential_ref(policy)

    @unittest.skipUnless(sys.platform == "linux" and Path("/dev/shm").is_dir(), "Linux tmpfs fd policy")
    def test_central_lease_fd_and_expiry(self):
        import pwd
        real_fstat = os.fstat
        uid = os.geteuid() or 18888
        with tempfile.TemporaryDirectory(dir="/dev/shm") as directory:
            path = Path(directory)
            lid = str(uuid.uuid4())
            leasefile = path / lid
            now = int(time.time())
            good = {"project": 3, "repository_id": RID, "issued_at": now - 5, "expires_at": now + 60,
                    "token": TOKEN}

            def write(doc):
                leasefile.write_text(json.dumps(doc))
                leasefile.chmod(0o600)

            def synthetic_uid(fd):
                st = real_fstat(fd)
                # The workshop has no nxv-github account or production root policy directory.
                if st.st_ino == path.stat().st_ino:
                    return types.SimpleNamespace(st_uid=0, st_mode=st.st_mode)
                return types.SimpleNamespace(st_uid=uid, st_mode=st.st_mode, st_nlink=st.st_nlink, st_size=st.st_size)

            with patch.object(worker, "CENTRAL_LEASES", path), patch.object(os, "fstat", side_effect=synthetic_uid), \
                    patch.object(os, "geteuid", return_value=uid), \
                    patch.object(pwd, "getpwuid", return_value=types.SimpleNamespace(pw_name="nxv-github")):
                write(good)
                self.assertEqual(worker.central_lease(lid, 3, RID), TOKEN)
                for changes, failure in (
                    ({"expires_at": now - 1}, "expired"), ({"issued_at": now + 100}, "expired"),
                    ({"expires_at": now + 901}, "expired"), ({"project": 8}, "scope_mismatch"),
                    ({"repository_id": RID + 10}, "scope_mismatch"), ({"extra": 1}, "scope_mismatch")):
                    with self.subTest(changes=changes):
                        write({**good, **changes})
                        with self.assertRaisesRegex(worker.Failure, failure):
                            worker.central_lease(lid, 3, RID)
                write(good)
                leasefile.chmod(0o640)
                with self.assertRaisesRegex(worker.Failure, "unsafe_central_lease"):
                    worker.central_lease(lid, 3, RID)
                leasefile.chmod(0o600)
                target = path / "target"
                os.link(leasefile, target)
                with self.assertRaisesRegex(worker.Failure, "unsafe_central_lease"):
                    worker.central_lease(lid, 3, RID)
                leasefile.unlink()
                leasefile.symlink_to(target)
                with self.assertRaises(OSError):
                    worker.central_lease(lid, 3, RID)


if __name__ == "__main__":
    unittest.main()
