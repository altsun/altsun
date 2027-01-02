import importlib.util
import io
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "publish_profile_update", ROOT / "scripts" / "publish_profile_update.py"
)
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)

BASE_FILES = {
    "README.md": b"# Synthetic profile\n",
    "README.vi.md": b"# Ho so mo phong\n",
    "data/github-traffic.json": b"{\"schema_version\":1}\n",
    "assets/languages.svg": b"<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>\n",
    "assets/traffic/en/repo-views-14d.svg": b"<svg>en-1</svg>\n",
    "assets/traffic/vi/repo-views-14d.svg": b"<svg>vi-1</svg>\n",
}


def git(cwd, *args, check=True):
    result = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and result.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result


def write_files(root, changes):
    for relative, data in changes.items():
        path = Path(root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))


class RepositoryFixture:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.bare = self.folder / "origin.git"
        self.work = self.folder / "work"
        git(self.folder, "init", "--bare", str(self.bare))
        git(self.bare, "symbolic-ref", "HEAD", "refs/heads/main")
        git(self.folder, "init", str(self.work))
        git(self.work, "checkout", "-b", "main")
        for key, value in (
            ("user.name", "Synthetic Test"),
            ("user.email", "synthetic@example.invalid"),
            ("core.autocrlf", "false"),
            ("commit.gpgsign", "false"),
        ):
            git(self.work, "config", key, value)
        git(self.work, "remote", "add", "origin", str(self.bare))
        write_files(self.work, BASE_FILES)
        self.commit_all("base")
        git(self.work, "push", "-u", "origin", "main")

    def commit_all(self, message):
        git(self.work, "add", "-A")
        git(self.work, "commit", "-m", message)

    def writer(self, name="writer"):
        writer = self.folder / name
        git(self.folder, "-c", "core.autocrlf=false", "clone", str(self.bare), str(writer))
        git(writer, "config", "user.name", "Synthetic Writer")
        git(writer, "config", "user.email", "writer@example.invalid")
        git(writer, "config", "core.autocrlf", "false")
        git(writer, "config", "commit.gpgsign", "false")
        return writer

    def remote_branch(self, name, changes, base="main"):
        writer = self.writer("branch-writer-" + name.replace("/", "-"))
        git(writer, "checkout", "-b", name, base)
        write_files(writer, changes)
        git(writer, "add", "-A")
        git(writer, "commit", "-m", "remote branch change")
        git(writer, "push", "origin", name)
        return git(self.bare, "rev-parse", "refs/heads/" + name).stdout.strip()

    def advance_main_non_managed(self):
        writer = self.writer("main-writer")
        write_files(writer, {"notes.txt": "main moved\n"})
        git(writer, "add", "-A")
        git(writer, "commit", "-m", "main non-managed advance")
        git(writer, "push", "origin", "main")

    def sync_work_main(self):
        git(self.work, "fetch", "origin", "main")
        git(self.work, "merge", "--ff-only", "origin/main")

    def has_remote_branch(self, name):
        return bool(
            git(self.bare, "ls-remote", "--heads", ".", "refs/heads/" + name).stdout.strip()
        )

    def remote_sha(self, name="main"):
        return git(self.bare, "rev-parse", "refs/heads/" + name).stdout.strip()

    def remote_file(self, ref, relative):
        return git(self.bare, "show", f"{ref}:{relative}").stdout


def pr_row(head, number=1, author="github-actions[bot]", files=("README.md",), **overrides):
    row = {
        "number": number,
        "headRefName": head,
        "baseRefName": "main",
        "author": {"login": author, "is_bot": True},
        "isCrossRepository": False,
        "headRepositoryOwner": {"login": "altsun"},
        "files": [{"path": path} for path in files],
        "url": f"https://example.invalid/pull/{number}",
    }
    row.update(overrides)
    return row


class PublishProfileUpdateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = RepositoryFixture(self._tmp.name)

    def run_publish(self, open_prs=(), run_id="run-1", create_impl=None, work=None):
        created = []

        def create(repo, head, base, title, body):
            created.append({"head": head, "base": base, "title": title, "body": body})
            return f"https://example.invalid/pull/{len(created) + 10}"

        creator = create_impl or create

        environment = {
            "GITHUB_REPOSITORY": "altsun/altsun",
            "GITHUB_RUN_ID": "500",
            "GITHUB_SERVER_URL": "https://github.com",
        }
        with mock.patch.dict(os.environ, environment, clear=False):
            result = publisher.publish(
                work or self.repo.work,
                list_open_prs_impl=lambda repo: list(open_prs),
                create_pr_impl=creator,
                run_id=run_id,
            )
        return result, created

    def test_no_changes_is_a_noop(self):
        result, created = self.run_publish()
        self.assertEqual(result, {"status": "NO_CHANGE"})
        self.assertEqual(created, [])
        self.assertFalse(self.repo.has_remote_branch(publisher.FIXED_BRANCH))

    def test_new_changes_publish_only_to_an_automation_branch(self):
        main_before = self.repo.remote_sha()
        changed = {
            "README.md": b"# Synthetic profile refreshed\n",
            "data/github-traffic.json": b"{\"schema_version\":1,\"views\":23}\n",
            "assets/traffic/en/new-badge.svg": b"<svg>new</svg>\n",
        }
        write_files(self.repo.work, changed)
        result, created = self.run_publish()
        self.assertEqual(result["status"], "PR_CREATED")
        self.assertEqual(result["branch"], publisher.FIXED_BRANCH)
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0]["base"], "main")
        self.assertEqual(self.repo.remote_sha(), main_before)
        for relative, data in changed.items():
            self.assertEqual(self.repo.remote_file(publisher.FIXED_BRANCH, relative), data.decode())
        self.assertIn("does not auto-merge or bypass", created[0]["body"])

    def test_branch_current_without_open_pr_reports_owner_action(self):
        self.repo.remote_branch(
            publisher.FIXED_BRANCH, {"README.md": b"# awaiting owner PR\n"}
        )
        branch_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        write_files(self.repo.work, {"README.md": b"# awaiting owner PR\n"})
        result, created = self.run_publish()
        self.assertEqual(result["status"], "BRANCH_CURRENT")
        self.assertEqual(result["branch"], publisher.FIXED_BRANCH)
        self.assertIn("compare/main...automation/profile-refresh", result["compare_url"])
        self.assertEqual(created, [])
        self.assertEqual(self.repo.remote_sha(publisher.FIXED_BRANCH), branch_sha)

    def test_pr_creation_failure_keeps_branch_and_reports_compare_url(self):
        write_files(self.repo.work, {"README.md": b"# branch pushed before PR failure\n"})

        def failing_create(repo, head, base, title, body):
            raise publisher.PublishError("GitHub Actions is not permitted to create pull requests")

        with self.assertRaises(publisher.PublishError) as caught:
            self.run_publish(create_impl=failing_create)
        self.assertIn("branch automation/profile-refresh was pushed", str(caught.exception))
        self.assertIn("compare/main...automation/profile-refresh", str(caught.exception))
        self.assertTrue(self.repo.has_remote_branch(publisher.FIXED_BRANCH))
        self.assertEqual(
            self.repo.remote_file(publisher.FIXED_BRANCH, "README.md"),
            "# branch pushed before PR failure\n",
        )

    def test_existing_open_pr_updates_with_main_and_fast_forward_history(self):
        old_sha = self.repo.remote_branch(
            publisher.FIXED_BRANCH, {"README.md": b"# older automation update\n"}
        )
        self.repo.advance_main_non_managed()
        write_files(self.repo.work, {"README.md": b"# newer automation update\n"})
        result, created = self.run_publish(open_prs=[pr_row(publisher.FIXED_BRANCH)])
        self.assertEqual(result["status"], "PR_UPDATED")
        self.assertEqual(created, [])
        new_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        self.assertNotEqual(old_sha, new_sha)
        self.assertEqual(git(self.repo.bare, "merge-base", "--is-ancestor", old_sha, new_sha, check=False).returncode, 0)
        self.assertEqual(self.repo.remote_file(publisher.FIXED_BRANCH, "README.md"), "# newer automation update\n")
        self.assertEqual(self.repo.remote_file(publisher.FIXED_BRANCH, "notes.txt"), "main moved\n")

    def test_existing_open_pr_with_same_outputs_is_current(self):
        old_sha = self.repo.remote_branch(
            publisher.FIXED_BRANCH, {"README.md": b"# same automation update\n"}
        )
        write_files(self.repo.work, {"README.md": b"# same automation update\n"})
        result, created = self.run_publish(open_prs=[pr_row(publisher.FIXED_BRANCH)])
        self.assertEqual(result["status"], "PR_CURRENT")
        self.assertEqual(created, [])
        self.assertEqual(self.repo.remote_sha(publisher.FIXED_BRANCH), old_sha)

    def test_unmanaged_file_on_automation_branch_fails_closed(self):
        old_sha = self.repo.remote_branch(
            publisher.FIXED_BRANCH,
            {"README.md": b"# branch with extra file\n", "notes.txt": "unmanaged\n"},
        )
        write_files(self.repo.work, {"README.md": b"# desired managed update\n"})
        with self.assertRaises(publisher.PublishError) as caught:
            self.run_publish()
        self.assertIn("automation branch contains unmanaged path(s): notes.txt", str(caught.exception))
        self.assertEqual(self.repo.remote_sha(publisher.FIXED_BRANCH), old_sha)

    def test_main_reports_owner_action_exit_code_for_branch_current(self):
        result = {
            "status": "BRANCH_CURRENT",
            "branch": publisher.FIXED_BRANCH,
            "compare_url": "https://example.invalid/compare/main...automation/profile-refresh",
        }
        with mock.patch.object(publisher, "publish", return_value=result), mock.patch(
            "sys.stderr", new_callable=io.StringIO
        ) as stderr:
            code = publisher.main(["--repo", str(self.repo.work)])
        self.assertEqual(code, 3)
        self.assertIn("Owner action required", stderr.getvalue())
        self.assertIn("compare/main...automation/profile-refresh", stderr.getvalue())

    def test_closed_unmerged_branch_is_fast_forward_updated(self):
        old_sha = self.repo.remote_branch(
            publisher.FIXED_BRANCH, {"README.md": b"# abandoned automation update\n"}
        )
        write_files(self.repo.work, {"README.md": b"# new automation update\n"})
        main_before = self.repo.remote_sha()
        result, created = self.run_publish()
        self.assertEqual(result["status"], "PR_CREATED")
        self.assertEqual(result["branch"], publisher.FIXED_BRANCH)
        self.assertEqual(len(created), 1)
        new_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        self.assertNotEqual(old_sha, new_sha)
        self.assertEqual(git(self.repo.bare, "merge-base", "--is-ancestor", old_sha, new_sha, check=False).returncode, 0)
        self.assertEqual(self.repo.remote_sha(), main_before)
        self.assertEqual(self.repo.remote_file(publisher.FIXED_BRANCH, "README.md"), "# new automation update\n")

    def test_merged_automation_branch_is_reused_fast_forward(self):
        old_sha = self.repo.remote_branch(
            publisher.FIXED_BRANCH, {"README.md": b"# merged automation update\n"}
        )
        writer = self.repo.writer("merge-writer")
        git(writer, "merge", "--no-ff", "--no-edit", "origin/" + publisher.FIXED_BRANCH)
        write_files(writer, {"merge.txt": "merged\n"})
        git(writer, "add", "-A")
        git(writer, "commit", "-m", "merge automation branch")
        git(writer, "push", "origin", "main")
        self.repo.sync_work_main()
        write_files(self.repo.work, {"README.md": b"# next automation update\n"})
        result, created = self.run_publish()
        self.assertEqual(result["status"], "PR_CREATED")
        self.assertEqual(result["branch"], publisher.FIXED_BRANCH)
        self.assertEqual(len(created), 1)
        new_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        self.assertEqual(git(self.repo.bare, "merge-base", "--is-ancestor", old_sha, new_sha, check=False).returncode, 0)

    def test_main_managed_change_during_run_fails_closed(self):
        writer = self.repo.writer("managed-main-writer")
        write_files(writer, {"README.md": "# main changed concurrently\n"})
        git(writer, "add", "-A")
        git(writer, "commit", "-m", "concurrent managed change")
        git(writer, "push", "origin", "main")
        main_after = self.repo.remote_sha()
        write_files(self.repo.work, {"README.md": "# stale local update\n"})
        with self.assertRaises(publisher.PublishError) as caught:
            self.run_publish()
        self.assertIn("main changed managed outputs", str(caught.exception))
        self.assertEqual(self.repo.remote_sha(), main_after)
        self.assertFalse(self.repo.has_remote_branch(publisher.FIXED_BRANCH))

    def test_unmanaged_change_fails_closed_before_remote_mutation(self):
        write_files(self.repo.work, {"README.md": "# changed\n", "notes.txt": "not managed\n"})
        reference = self.repo.remote_sha()
        with self.assertRaises(publisher.PublishError) as caught:
            self.run_publish()
        self.assertIn("unmanaged path", str(caught.exception))
        self.assertEqual(self.repo.remote_sha(), reference)
        self.assertFalse(self.repo.has_remote_branch(publisher.FIXED_BRANCH))

    def test_open_pr_outside_automation_ownership_or_scope_is_rejected(self):
        write_files(self.repo.work, {"README.md": "# changed\n"})
        bad_rows = (
            pr_row(publisher.FIXED_BRANCH, files=("README.md", "notes.txt")),
            pr_row(publisher.FIXED_BRANCH, author="external-user"),
            pr_row(publisher.FIXED_BRANCH, isCrossRepository=True),
        )
        for row in bad_rows:
            with self.subTest(row=row):
                with self.assertRaises(publisher.PublishError):
                    self.run_publish(open_prs=[row])
        with self.assertRaises(publisher.PublishError):
            self.run_publish(open_prs=[
                pr_row(publisher.FIXED_BRANCH + "-one"),
                pr_row(publisher.FIXED_BRANCH + "-two"),
            ])
        self.assertFalse(self.repo.has_remote_branch(publisher.FIXED_BRANCH))

    def test_owner_opened_pr_for_automation_branch_is_updated(self):
        old_sha = self.repo.remote_branch(
            publisher.FIXED_BRANCH, {"README.md": b"# owner-opened branch old\n"}
        )
        write_files(self.repo.work, {"README.md": b"# owner-opened branch new\n"})
        result, created = self.run_publish(open_prs=[pr_row(publisher.FIXED_BRANCH, author="altsun")])
        self.assertEqual(result["status"], "PR_UPDATED")
        self.assertEqual(created, [])
        self.assertEqual(self.repo.remote_file(publisher.FIXED_BRANCH, "README.md"), "# owner-opened branch new\n")
        new_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        self.assertNotEqual(new_sha, old_sha)
        self.assertEqual(git(self.repo.bare, "merge-base", "--is-ancestor", old_sha, new_sha, check=False).returncode, 0)

    def test_protected_main_rejects_direct_push_and_accepts_automation_branch(self):
        hooks = self.repo.bare / "hooks"
        hook = hooks / "pre-receive"
        hook.write_text(
            "#!/bin/sh\n"
            "while read old new ref; do\n"
            "  if [ \"$ref\" = \"refs/heads/main\" ]; then\n"
            "    echo 'main is protected' >&2\n"
            "    exit 1\n"
            "  fi\n"
            "done\n"
            "exit 0\n",
            encoding="utf-8",
        )
        hook.chmod(0o755)
        writer = self.repo.writer("protected-direct-writer")
        write_files(writer, {"notes.txt": "direct attempt\n"})
        git(writer, "add", "-A")
        git(writer, "commit", "-m", "direct main attempt")
        rejected = git(writer, "push", "origin", "main", check=False)
        self.assertNotEqual(rejected.returncode, 0, "pre-receive hook did not protect main")
        self.assertIn("protected", rejected.stderr.lower())
        main_after_rejection = self.repo.remote_sha()
        write_files(self.repo.work, {"README.md": "# protected branch compatible update\n"})
        result, created = self.run_publish()
        self.assertEqual(result["status"], "PR_CREATED")
        self.assertEqual(len(created), 1)
        self.assertEqual(self.repo.remote_sha(), main_after_rejection)
        self.assertTrue(self.repo.has_remote_branch(result["branch"]))

    def test_repeated_runs_reuse_fixed_branch_and_identical_content_is_current(self):
        main_before = self.repo.remote_sha()
        write_files(self.repo.work, {"README.md": b"# repeated run v1\n"})
        first, first_created = self.run_publish(run_id="run-1")
        self.assertEqual(first["status"], "PR_CREATED")
        self.assertEqual(first["branch"], publisher.FIXED_BRANCH)
        self.assertEqual(len(first_created), 1)
        first_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        second_work = self.repo.writer("repeated-run-2")
        write_files(second_work, {"README.md": b"# repeated run v2\n"})
        second, second_created = self.run_publish(work=second_work, run_id="run-2")
        self.assertEqual(second["status"], "PR_CREATED")
        self.assertEqual(second["branch"], publisher.FIXED_BRANCH)
        self.assertEqual(len(second_created), 1)
        second_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        self.assertNotEqual(second_sha, first_sha)
        self.assertEqual(git(self.repo.bare, "merge-base", "--is-ancestor", first_sha, second_sha, check=False).returncode, 0)
        heads = sorted(git(self.repo.bare, "for-each-ref", "--format=%(refname:short)", "refs/heads").stdout.splitlines())
        self.assertEqual(heads, [publisher.FIXED_BRANCH, "main"])
        third_work = self.repo.writer("repeated-run-3")
        write_files(third_work, {"README.md": b"# repeated run v2\n"})
        third, third_created = self.run_publish(work=third_work, run_id="run-3")
        self.assertEqual(third["status"], "BRANCH_CURRENT")
        self.assertEqual(third_created, [])
        self.assertEqual(self.repo.remote_sha(publisher.FIXED_BRANCH), second_sha)
        fourth_work = self.repo.writer("repeated-run-4")
        write_files(fourth_work, {"README.md": b"# repeated run v3\n"})
        fourth, fourth_created = self.run_publish(
            work=fourth_work, open_prs=[pr_row(publisher.FIXED_BRANCH, author="altsun")], run_id="run-4"
        )
        self.assertEqual(fourth["status"], "PR_UPDATED")
        self.assertEqual(fourth_created, [])
        third_sha = self.repo.remote_sha(publisher.FIXED_BRANCH)
        self.assertEqual(git(self.repo.bare, "merge-base", "--is-ancestor", second_sha, third_sha, check=False).returncode, 0)
        self.assertEqual(self.repo.remote_sha(), main_before)
        self.assertEqual(self.repo.remote_file(publisher.FIXED_BRANCH, "README.md"), "# repeated run v3\n")

    def test_safe_target_predicate_positive_and_negative_controls(self):
        self.assertTrue(publisher.is_safe_target("automation/profile-refresh"))
        self.assertTrue(publisher.is_safe_target("automation/profile-refresh-123"))
        for target in ("main", "refs/heads/main", "automation/profile-refresh/../main", "", None):
            with self.subTest(target=target):
                self.assertFalse(publisher.is_safe_target(target))

    def test_mutated_target_policy_still_rejects_main_before_push(self):
        write_files(self.repo.work, {"README.md": b"# mutated target guard\n"})
        main_before = self.repo.remote_sha()
        with mock.patch.object(publisher, "FIXED_BRANCH", "main"), mock.patch.object(
            publisher, "BRANCH_RE", re.compile(r"^(main|automation/.*)$")
        ):
            with self.assertRaises(publisher.PublishError) as caught:
                self.run_publish()
        self.assertIn("refusing to publish to a non-automation branch", str(caught.exception))
        self.assertEqual(self.repo.remote_sha(), main_before)
        self.assertFalse(self.repo.has_remote_branch(publisher.FIXED_BRANCH))

    def test_git_failure_does_not_expose_a_synthetic_token(self):
        message = publisher._safe(
            "fatal: unable to access 'https://x-access-token:github_pat_SECRET@example.invalid/repo.git/'"
        )
        self.assertNotIn("github_pat_SECRET", message)
        self.assertNotIn("x-access-token:github_pat_SECRET", message)
        self.assertIn("https://***@", message)


class WorkflowContractTests(unittest.TestCase):
    def test_single_serialized_pr_only_workflow_contract(self):
        workflow = (ROOT / ".github" / "workflows" / "update-traffic.yml").read_text(encoding="utf-8")
        self.assertFalse((ROOT / ".github" / "workflows" / "update-profile.yml").exists())
        self.assertNotIn("git push", workflow)
        self.assertNotIn("push:", workflow)
        self.assertIn("contents: write", workflow)
        self.assertIn("pull-requests: write", workflow)
        self.assertIn("group: profile-refresh", workflow)
        self.assertIn("fetch-depth: 0", workflow)
        self.assertIn("continue-on-error: true", workflow)
        self.assertIn("scripts/publish_profile_update.py", workflow)
        self.assertIn("scripts/update_stats.py", workflow)
        self.assertEqual(workflow.count("secrets.TRAFFIC_TOKEN"), 1)
        self.assertIn("steps.stats.outcome != 'failure'", workflow)
        self.assertIn("--require-fresh", workflow)
        self.assertNotIn("--force", workflow)

    def test_publisher_source_has_no_force_push_path(self):
        source = (ROOT / "scripts" / "publish_profile_update.py").read_text(encoding="utf-8")
        self.assertNotIn("--force", source)
        self.assertNotIn("--force-with-lease", source)
        self.assertIn("refusing to publish to a non-automation branch", source)


if __name__ == "__main__":
    unittest.main()
