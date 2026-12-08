# SPDX-License-Identifier: AGPL-3.0-only
"""Use real Git and independent temporary project directories, with no network."""
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "foundation"))
import project_git as git


class ProjectGitTest(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.project = 17
        self.repo = self.root / str(self.project)
        self.state = git.overview(self.root, self.project)

    def act(self, operation, **fields):
        request = {"revision": self.state["revision"], "action": operation, **fields}
        result = git.action(self.root, self.project, request)
        if operation not in {"diff", "commit_detail", "export_bundle"}:
            self.state = result
        return result

    def add(self, path, data):
        return self.act("add_file", path=path, content_base64=base64.b64encode(data).decode())

    def denied(self, code, call, *args, **kwargs):
        with self.assertRaises(git.ProjectGitError) as failed:
            call(*args, **kwargs)
        self.assertEqual(failed.exception.code, code)

    def test_head_state_and_net_worktree_lines(self):
        counts = lambda a, d: {"added": a, "deleted": d, "complete": True, "binary_files": 0}
        self.assertEqual((self.state["head_state"], self.state["diff_stats"]), ("uninitialized", None))
        self.act("init")
        self.assertEqual((self.state["head_state"], self.state["diff_stats"]), ("unborn", counts(0, 0)))
        f = self.repo / "example.txt"
        f.write_bytes(b"one\ntwo\n")
        (self.repo / "untracked.txt").write_bytes(b"never counted\n")
        self.state = git.overview(self.root, self.project)
        self.assertEqual(self.state["diff_stats"], counts(0, 0))
        self.act("stage", path=f.name)
        f.write_bytes(b"one\ntwo\nthree\n")
        self.state = git.overview(self.root, self.project)
        self.assertEqual(self.state["diff_stats"], counts(3, 0))
        self.act("commit", message="Initial two lines")
        self.assertEqual((self.state["head_state"], self.state["diff_stats"]), ("branch", counts(1, 0)))
        head = self.state["head"]
        self.act("stage", path=f.name)
        f.write_bytes(b"one\ntwo\n")  # Revert only the worktree. Index still has the third line.
        index = self.repo / ".git/index"
        old_index = (index.read_bytes(), index.stat().st_mtime_ns)
        self.state = git.overview(self.root, self.project)
        self.assertEqual(self.state["diff_stats"], counts(0, 0))
        self.assertEqual(old_index, (index.read_bytes(), index.stat().st_mtime_ns))
        f.write_bytes(b"one\nreplaced\nlast\n")
        self.state = git.overview(self.root, self.project)
        self.assertEqual(self.state["diff_stats"], counts(2, 1))
        git.run_git(self.repo, ["switch", "--detach", head])
        self.state = git.overview(self.root, self.project)
        self.assertEqual((self.state["head_state"], self.state["branch"], self.state["head"]),
                         ("detached", None, head))
        self.assertEqual(self.state["diff_stats"], counts(2, 1))
        self.denied("detached_head", self.act, "commit", message="must remain on a named branch")
        self.denied("detached_head", self.act, "export_bundle")

    def test_diff_stats_binary_rename_and_limits(self):
        self.act("init")
        a = self.repo / "first.txt"
        a.write_bytes(b"one\ntwo\nthree\nfour\nfive\n")
        binary = self.repo / "blob.bin"
        binary.write_bytes(b"\0base")
        git.run_git(self.repo, ["add", "--", a.name, binary.name])
        self.state = git.overview(self.root, self.project)
        self.assertEqual(self.state["diff_stats"], {"added": 5, "deleted": 0, "complete": False, "binary_files": 1})
        self.act("commit", message="Initial")
        git.run_git(self.repo, ["mv", "--", a.name, "new name.txt"])
        moved = self.repo / "new name.txt"
        moved.write_bytes(moved.read_bytes() + b"six\n")
        binary.write_bytes(b"\0replaced")
        state = lambda: git.overview(self.root, self.project)
        self.assertEqual(state()["diff_stats"], {"added": 1, "deleted": 0, "complete": False, "binary_files": 1})
        for bound, limit in (("STATS_OUTPUT", 10), ("MAX_ROWS", 2), ("STATS_SECONDS", 0)):
            with self.subTest(bound=bound), patch.object(git, bound, limit):
                result = state()
                self.assertIsNone(result["diff_stats"])
                self.assertEqual(result["head_state"], "branch")
                self.assertEqual(result["head"], self.state["head"])
                self.assertTrue(result["changes"])
        # A deleted large base blob and a large working file can each exceed the comparison budget.
        git.run_git(self.repo, ["restore", "--source=HEAD", "--staged", "--worktree", "--", "."])
        a.unlink()
        with patch.object(git, "STATS_BYTES", 4):
            self.assertIsNone(state()["diff_stats"])
        a.write_bytes(b"X" * 100)
        with patch.object(git, "STATS_BYTES", 50):
            self.assertIsNone(state()["diff_stats"])

    def test_numstat_overflow_and_unmerged_index_do_not_hide_repository(self):
        self.act("init")
        name = "long-name-" + "x" * 75
        path = self.repo / name
        path.write_bytes(b"initial\n")
        git.run_git(self.repo, ["add", "--", name])
        with patch.object(git, "STATS_OUTPUT", 64):
            # The empty-tree ID fits, but Git's real NUL-terminated numstat row does not.
            self.state = git.overview(self.root, self.project)
            self.assertIsNone(self.state["diff_stats"])
            self.assertEqual(self.state["changes"][0]["path"], name)
        self.act("commit", message="Initial")
        git.run_git(self.repo, ["switch", "-c", "other"])
        def revision(line):
            path.write_bytes(line)
            git.run_git(self.repo, ["add", "--", name])
            git.run_git(self.repo, ["-c", "user.name=QA", "-c", "user.email=qa@localhost",
                                    "commit", "-m", "Diverge"])
        revision(b"other\n")
        git.run_git(self.repo, ["switch", "main"])
        revision(b"main\n")
        git.run_git(self.repo, ["-c", "user.name=QA", "-c", "user.email=qa@localhost",
                                "merge", "--no-edit", "other"], ok=(1,))
        actual = git.overview(self.root, self.project)
        self.assertEqual(actual["head_state"], "branch")
        self.assertEqual((actual["changes"][0]["index"], actual["changes"][0]["worktree"]), ("U", "U"))
        self.assertIsNone(actual["diff_stats"])

    def test_normal_git_workflow(self):
        self.repo.mkdir()
        (self.repo / "existing.txt").write_text("already here\n", encoding="utf-8")
        self.assertFalse(self.state["initialized"])
        self.act("init")
        self.assertEqual(self.state["branch"], "main")
        self.assertIsNone(self.state["head"])
        self.assertEqual([r["path"] for r in self.state["changes"]], ["existing.txt"])
        self.assertIn("+already here", self.act("diff", path="existing.txt")["diff"])
        self.act("stage", path="existing.txt")
        self.assertIn("+already here", self.act("diff", path="existing.txt", staged=True)["diff"])
        self.act("unstage", path="existing.txt")
        self.assertEqual(self.state["changes"][0]["index"], "?")
        self.act("stage", path="existing.txt")
        self.act("commit", message="Initial file")
        first = self.state["head"]
        self.assertEqual(self.state["commits"][0]["subject"], "Initial file")
        self.act("branch_create", branch="skuska/novy")
        self.act("branch_switch", branch="skuska/novy")
        self.add("data/odd [name].txt", "Zmena ž\n".encode())
        self.denied("working_tree_not_clean", self.act, "branch_switch", branch="main")
        self.act("stage", path="data/odd [name].txt")
        self.act("commit", message="Druhý súbor")
        second = self.state["head"]
        self.assertNotEqual(second, first)
        self.assertEqual([row["hash"] for row in self.state["commits"]], [second, first])
        self.act("branch_switch", branch="main")
        self.assertFalse((self.repo / "data/odd [name].txt").exists())
        (self.repo / "existing.txt").unlink()
        self.state = git.overview(self.root, self.project)
        self.act("stage", path="existing.txt")
        self.assertEqual(self.state["changes"][0]["index"], "D")
        self.act("unstage", path="existing.txt")
        self.assertEqual(self.state["changes"][0]["worktree"], "D")

    def test_stale_selection_and_isolation(self):
        self.act("init")
        self.add("notes.txt", b"first\n")
        stale = self.state["revision"]
        (self.repo / "notes.txt").write_bytes(b"second version\n")
        self.denied("stale_repository", self.act, "stage", path="notes.txt", revision=stale)
        self.state = git.overview(self.root, self.project)
        self.denied("file_already_exists", self.add, "notes.txt", b"replace")
        self.assertEqual((self.repo / "notes.txt").read_bytes(), b"second version\n")
        other = git.overview(self.root, self.project + 1)
        self.assertFalse(other["initialized"])
        self.assertNotIn("notes.txt", str(other))
        with git.lock_project(self.root, self.project):
            self.denied("repository_busy", self.act, "stage", path="notes.txt")

    def test_refusals(self):
        self.act("init")
        for path, error in (("../escape.txt", "invalid_repository_path"), (".git/notes", "protected_repository_path"),
                            ("sub/.env.local", "protected_repository_path"), ("C:/drive", "protected_repository_path")):
            with self.subTest(path=path):
                self.denied(error, self.add, path, b"x")
        self.denied("invalid_file_encoding", self.act, "add_file", path="test.txt", content_base64="===!")
        self.denied("invalid_file_size", self.add, "test.bin", b"x" * (git.MAX_FILE + 1))
        self.add(".gitignore", b"generated/\n")
        self.denied("file_ignored", self.add, "generated/build.txt", b"data")
        self.assertFalse((self.repo / "generated/build.txt").exists())
        self.denied("nothing_staged", self.act, "commit", message="Test")
        self.denied("invalid_branch", self.act, "branch_create", branch="-not-a-branch")
        self.denied("invalid_project", git.overview, self.root, "../7")
        subprocess.run(["git", "-C", str(self.repo), "config", "example.extension", "off"], check=True)
        self.denied("unsupported_repository_config", git.overview, self.root, self.project)

    def test_path_containment(self):
        self.act("init")
        target = self.root / "other-project"
        target.mkdir()
        try:
            (self.repo / "link").symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("directory symlinks unavailable")
        self.state = git.overview(self.root, self.project)
        self.denied("unsafe_repository_path", self.add, "link/a.txt", b"x")
        self.assertFalse((target / "a.txt").exists())

    def test_existing_unmanaged_repository_is_preserved(self):
        self.repo.mkdir()
        subprocess.run(["git", "init", "--quiet", str(self.repo)], check=True)
        self.denied("unmanaged_repository", git.overview, self.root, self.project)
        self.denied("stale_repository", self.act, "init")
        self.assertFalse((self.repo / ".git/nexus-managed").exists())

    def test_update_and_historical_commit(self):
        self.act("init")
        filename = "notes [1].txt"
        self.add(filename, b"before\n")
        data = {"path": filename, "content_base64": base64.b64encode(b"after\n").decode()}
        self.denied("tracked_file_required", self.act, "update_file", **data)
        self.act("stage", path=filename)
        self.act("commit", message="Initial file")
        initial = self.state["head"]
        details = self.act("commit_detail", hash=initial)
        self.assertIn("+before", details["diff"])
        self.assertEqual(details["files"], [{"path": filename, "status": "A", "protected": False}])
        self.assertFalse(details["truncated"])
        self.act("branch_create", branch="work")
        self.act("branch_switch", branch="work")
        self.act("update_file", **data)
        self.assertEqual(self.state["changes"][0]["worktree"], "M")
        self.act("stage", path=filename)
        self.act("commit", message="Update tracked text")
        update = self.state["head"]
        details = self.act("commit_detail", hash=update)
        self.assertEqual(details["subject"], "Update tracked text")
        self.assertEqual(details["files"][0]["status"], "M")
        self.assertIn("-before", details["diff"])
        self.assertIn("+after", details["diff"])
        self.assertFalse(details["redacted"])
        self.act("branch_switch", branch="main")
        self.denied("commit_not_found", self.act, "commit_detail", hash=update)
        self.denied("invalid_commit", self.act, "commit_detail", hash=initial[:12])
        old_revision = self.state["revision"]
        (self.repo / filename).write_bytes(b"concurrent edit\n")
        self.denied("stale_repository", self.act, "update_file", revision=old_revision, **data)
        self.assertEqual((self.repo / filename).read_bytes(), b"concurrent edit\n")

    def test_bundle_full_single_branch_and_no_uncommitted_work(self):
        def cli(cwd, *args):
            return subprocess.check_output(["git", "-C", str(cwd), *args], stderr=subprocess.PIPE)

        def new_file(name, data):
            self.add(name, data)
            self.act("stage", path=name)
            self.act("commit", message=name)

        self.act("init")
        self.denied("first_commit_required", self.act, "export_bundle")
        new_file("base.txt", b"root commit\n")
        first = self.state["head"]
        branch = "integration/branch-a"
        self.act("branch_create", branch=branch)
        new_file("different-branch.txt", b"other branch\n")
        unrelated = self.state["head"]
        cli(self.repo, "tag", branch, unrelated)  # Ambiguous short names must never select a tag.
        self.act("branch_switch", branch=branch)
        saved = self.state["revision"]
        new_file("selected.txt", b"committed bytes\n")
        head = self.state["head"]
        self.denied("stale_repository", self.act, "export_bundle", revision=saved)
        self.act("update_file", path="selected.txt", content_base64=base64.b64encode(b"staged only\n").decode())
        self.act("stage", path="selected.txt")
        self.act("update_file", path="selected.txt", content_base64=base64.b64encode(b"unstaged only\n").decode())
        self.add("private-draft.txt", b"untracked only\n")
        idx = self.repo / ".git/index"
        index_bytes = idx.read_bytes()
        original_revision = self.state["revision"]
        result = self.act("export_bundle")
        self.assertEqual(self.state["revision"], original_revision)
        self.assertEqual(idx.read_bytes(), index_bytes)
        self.assertEqual(git.overview(self.root, self.project)["revision"], original_revision)
        self.assertEqual(set(result), {"branch", "head", "sha256", "size", "content_base64"})
        self.assertEqual((result["branch"], result["head"]), (branch, head))
        raw = base64.b64decode(result["content_base64"], validate=True)
        self.assertEqual(base64.b64encode(raw).decode(), result["content_base64"])
        self.assertEqual(result["size"], len(raw))
        self.assertLessEqual(len(raw), git.MAX_BUNDLE)
        self.assertEqual(result["sha256"], hashlib.sha256(raw).hexdigest())
        bundle = self.root / "selected.bundle"
        bundle.write_bytes(raw)
        cli(self.repo, "bundle", "verify", str(bundle))
        self.assertEqual(cli(self.root, "bundle", "list-heads", str(bundle)), f"{head} refs/heads/{branch}\n".encode())
        clone = self.root / "clone"
        cli(self.root, "clone", "--single-branch", "--branch", branch, str(bundle), str(clone))
        self.assertEqual(cli(clone, "rev-list", "HEAD").splitlines(), [head.encode(), first.encode()])
        self.assertEqual(cli(clone, "ls-tree", "-r", "--name-only", "HEAD").splitlines(), [b"base.txt", b"selected.txt"])
        self.assertEqual(cli(clone, "show", "HEAD:selected.txt"), b"committed bytes\n")
        self.assertFalse((clone / "private-draft.txt").exists())
        self.assertFalse((clone / "different-branch.txt").exists())
        for marker in (b"staged only\n", b"unstaged only\n", b"untracked only\n"):
            oid = subprocess.check_output(["git", "hash-object", "--stdin"], input=marker).decode().strip()
            with self.assertRaises(subprocess.CalledProcessError):
                cli(clone, "cat-file", "-e", oid)
        with self.assertRaises(subprocess.CalledProcessError):
            cli(clone, "cat-file", "-e", unrelated)
        cli(self.repo, "switch", "--detach", head)
        self.state = git.overview(self.root, self.project)
        self.denied("detached_head", self.act, "export_bundle")

    def test_bundle_refuses_oversize_and_incomplete_history(self):
        self.act("init")
        # A regular existing file fits the stage limit but cannot fit into a 16 MiB bundle.
        (self.repo / "large.bin").write_bytes(os.urandom(git.MAX_BUNDLE + 65536))
        self.state = git.overview(self.root, self.project)
        self.act("stage", path="large.bin")
        self.act("commit", message="Large file")
        original = self.state
        self.denied("bundle_too_large", self.act, "export_bundle")
        self.assertEqual(git.overview(self.root, self.project), original)
        (self.repo / ".git/shallow").write_text(original["head"] + "\n", encoding="ascii")
        self.state = git.overview(self.root, self.project)
        self.denied("bundle_incomplete_history", self.act, "export_bundle")


if __name__ == "__main__":
    unittest.main()
