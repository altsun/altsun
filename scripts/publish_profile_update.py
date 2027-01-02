#!/usr/bin/env python3
"""Publish generated profile outputs through a pull request, never by pushing main."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BASE = "main"
FIXED_BRANCH = "automation/profile-refresh"
BRANCH_RE = re.compile(r"^automation/profile-refresh(?:-[A-Za-z0-9._-]+)?$")
TITLE = "docs: refresh profile statistics and traffic badges"
EXACT_MANAGED = (
    "README.md",
    "README.vi.md",
    "data/github-traffic.json",
    "assets/languages.svg",
)
ASSET_PREFIX = "assets/traffic/"
MANAGED_SPECS = (*EXACT_MANAGED, "assets/traffic")
BOT_LOGINS = frozenset(("github-actions[bot]", "app/github-actions", "github-actions"))


class PublishError(Exception):
    """A fail-closed publication problem with a sanitized message."""


def _safe(text):
    text = re.sub(r"https?://[^\s@]+@", "https://***@", str(text))
    text = re.sub(r"(github_pat_[A-Za-z0-9_]+|gh[pousr]_[A-Za-z0-9]+)", "***", text)
    return " ".join(text.split())[:1200]


def _git(repo, *args, check=True, binary=False):
    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=not binary,
        encoding=None if binary else "utf-8",
        errors=None if binary else "replace",
    )
    if check and completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", "replace") if binary else completed.stderr
        raise PublishError(
            f"git {args[0]} failed (exit {completed.returncode}): {_safe(stderr)}"
        )
    return completed


def _gh(repo, *args):
    completed = subprocess.run(
        ["gh", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=os.environ.copy(),
    )
    if completed.returncode != 0:
        raise PublishError(f"gh {args[0]} failed: {_safe(completed.stderr)}")
    return completed.stdout.strip()


def repository_slug(repo):
    slug = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if slug:
        return slug
    return _gh(repo, "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")


def list_open_prs(repo):
    raw = _gh(
        repo,
        "pr",
        "list",
        "--repo",
        repository_slug(repo),
        "--state",
        "open",
        "--limit",
        "1000",
        "--json",
        "number,title,headRefName,baseRefName,author,isCrossRepository,"
        "headRepositoryOwner,files,url",
    )
    try:
        rows = json.loads(raw)
    except json.JSONDecodeError:
        raise PublishError("gh returned invalid JSON for open pull requests") from None
    if not isinstance(rows, list):
        raise PublishError("gh returned an unexpected open pull request shape")
    if len(rows) >= 1000:
        raise PublishError("open pull request page limit reached")
    return rows


def create_pr(repo, head, base, title, body):
    return _gh(
        repo,
        "pr",
        "create",
        "--repo",
        repository_slug(repo),
        "--base",
        base,
        "--head",
        head,
        "--title",
        title,
        "--body",
        body,
    )


def is_safe_target(target):
    """Return true only for an automation branch distinct from the base branch."""
    return isinstance(target, str) and target != BASE and bool(BRANCH_RE.fullmatch(target))


def is_managed(path):
    if not isinstance(path, str) or not path or "\\" in path:
        return False
    pure = PurePosixPath(path)
    if pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        return False
    normalized = pure.as_posix()
    if normalized in EXACT_MANAGED:
        return True
    if len(pure.parts) >= 3 and pure.parts[0] == "assets" and pure.parts[1] == "traffic":
        return pure.suffix == ".svg"
    return False


def changed_paths(repo):
    tracked = _git(repo, "diff", "--name-only", "-z", "HEAD").stdout
    untracked = _git(
        repo, "ls-files", "--others", "--exclude-standard", "-z"
    ).stdout
    return sorted({item for item in (tracked + untracked).split("\0") if item})


def snapshot_managed(repo):
    repo = Path(repo)
    files = {}
    for relative in EXACT_MANAGED:
        path = repo / relative
        if not path.is_file() or path.is_symlink():
            raise PublishError(f"required managed file is missing or not regular: {relative}")
        files[relative] = path.read_bytes()
    asset_dir = repo / "assets" / "traffic"
    if not asset_dir.is_dir():
        raise PublishError("assets/traffic directory is missing")
    for path in sorted(asset_dir.rglob("*")):
        if path.is_symlink():
            raise PublishError("managed badge path must not be a symlink")
        if not path.is_file() or path.suffix != ".svg":
            continue
        relative = path.relative_to(repo).as_posix()
        if not is_managed(relative):
            raise PublishError(f"unexpected managed badge path: {relative}")
        files[relative] = path.read_bytes()
    return files


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def restore_managed(repo, files):
    repo = Path(repo)
    asset_dir = repo / "assets" / "traffic"
    desired_assets = {path for path in files if path.startswith(ASSET_PREFIX)}
    if asset_dir.exists():
        for path in sorted(asset_dir.rglob("*.svg"), reverse=True):
            relative = path.relative_to(repo).as_posix()
            if relative not in desired_assets:
                path.unlink()
    for relative, data in files.items():
        _atomic_write(repo / relative, data)


def ref_managed(repo, ref):
    files = {}
    for relative in EXACT_MANAGED:
        result = _git(repo, "show", f"{ref}:{relative}", check=False, binary=True)
        if result.returncode != 0:
            return None
        files[relative] = result.stdout
    tree = _git(
        repo, "ls-tree", "-r", "--name-only", ref, "assets/traffic", check=False
    )
    if tree.returncode != 0:
        return None
    for relative in (line.strip() for line in tree.stdout.splitlines()):
        if not relative.endswith(".svg"):
            continue
        result = _git(repo, "show", f"{ref}:{relative}", check=False, binary=True)
        if result.returncode != 0:
            return None
        files[relative] = result.stdout
    return files


def validate_open_prs(repo, rows):
    matches = []
    owner = repository_slug(repo).split("/", 1)[0]
    for row in rows:
        if not isinstance(row, dict):
            raise PublishError("gh returned a malformed pull request row")
        head = row.get("headRefName")
        if not isinstance(head, str) or not BRANCH_RE.fullmatch(head):
            continue
        author = row.get("author") if isinstance(row.get("author"), dict) else {}
        head_owner = (
            row.get("headRepositoryOwner")
            if isinstance(row.get("headRepositoryOwner"), dict)
            else {}
        )
        files = row.get("files")
        if (
            row.get("baseRefName") != BASE
            or row.get("isCrossRepository") is not False
            or head_owner.get("login") != owner
            or (author.get("login") not in BOT_LOGINS and author.get("login") != owner)
            or not isinstance(files, list)
            or len(files) >= 100
        ):
            raise PublishError(f"automation pull request ownership or shape is unverified: #{row.get('number')}")
        for entry in files:
            relative = entry.get("path") if isinstance(entry, dict) else entry
            if not is_managed(relative):
                raise PublishError(f"automation pull request contains unmanaged path: {relative}")
        matches.append(row)
    if len(matches) > 1:
        raise PublishError("more than one open automation pull request")
    return matches[0] if matches else None


def _managed_diff(repo, old, new):
    raw = _git(
        repo, "diff", "--name-only", "-z", old, new, "--", *MANAGED_SPECS
    ).stdout
    return sorted(item for item in raw.split("\0") if item and is_managed(item))


def validate_branch_scope(repo, ref):
    base = _git(repo, "merge-base", "origin/main", ref, check=False)
    if base.returncode != 0:
        raise PublishError("automation branch is not related to origin/main")
    raw = _git(
        repo,
        "diff",
        "--name-only",
        "--no-renames",
        "-z",
        base.stdout.strip(),
        ref,
    ).stdout
    changed = sorted(item for item in raw.split("\0") if item)
    unexpected = [item for item in changed if not is_managed(item)]
    if unexpected:
        raise PublishError(
            "automation branch contains unmanaged path(s): " + ", ".join(unexpected)
        )


def compare_url(repo, branch):
    slug = repository_slug(repo)
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    return f"{server}/{slug}/compare/{BASE}...{branch}?expand=1"


def publish(
    repo=ROOT,
    list_open_prs_impl=list_open_prs,
    create_pr_impl=create_pr,
    run_id=None,
):
    repo = Path(repo).resolve()
    _git(repo, "rev-parse", "--git-dir")
    changed = changed_paths(repo)
    if not changed:
        return {"status": "NO_CHANGE"}
    for relative in changed:
        if not is_managed(relative):
            raise PublishError(f"unmanaged path cannot be published: {relative}")
        target = repo / relative
        if not target.is_file() or target.is_symlink():
            raise PublishError(f"managed output must exist as a regular file: {relative}")
    files = snapshot_managed(repo)
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    open_rows = list_open_prs_impl(repo)
    open_pr = validate_open_prs(repo, open_rows)
    fetch_specs = ["refs/heads/main:refs/remotes/origin/main"]
    if open_pr is not None:
        head = open_pr["headRefName"]
        fetch_specs.append(f"refs/heads/{head}:refs/remotes/origin/{head}")
    _git(repo, "fetch", "origin", *fetch_specs)
    main_sha = _git(repo, "rev-parse", "origin/main").stdout.strip()
    if _git(repo, "merge-base", "--is-ancestor", base_sha, main_sha, check=False).returncode != 0:
        raise PublishError("checkout base is not an ancestor of origin/main")
    if main_sha != base_sha:
        moved = _managed_diff(repo, base_sha, main_sha)
        if moved:
            raise PublishError("main changed managed outputs during the run: " + ", ".join(moved))
    if open_pr is not None:
        branch_ref = "origin/" + open_pr["headRefName"]
        if ref_managed(repo, branch_ref) == files:
            return {
                "status": "PR_CURRENT",
                "branch": open_pr["headRefName"],
                "number": open_pr.get("number"),
                "url": open_pr.get("url"),
            }
    fixed_fetched = False
    if open_pr is None:
        remote = _git(
            repo,
            "ls-remote",
            "--heads",
            "origin",
            f"refs/heads/{FIXED_BRANCH}",
        ).stdout.strip()
        if remote:
            _git(
                repo,
                "fetch",
                "origin",
                f"refs/heads/{FIXED_BRANCH}:refs/remotes/origin/{FIXED_BRANCH}",
            )
            fixed_fetched = True
            validate_branch_scope(repo, "origin/" + FIXED_BRANCH)
            if ref_managed(repo, "origin/" + FIXED_BRANCH) == files:
                return {
                    "status": "BRANCH_CURRENT",
                    "branch": FIXED_BRANCH,
                    "compare_url": compare_url(repo, FIXED_BRANCH),
                }
    token = run_id or os.environ.get("GITHUB_RUN_ID") or uuid.uuid4().hex[:12]
    token = re.sub(r"[^A-Za-z0-9._-]", "-", str(token))[:64] or uuid.uuid4().hex[:12]
    local_branch = f"refresh-incoming-{token}"
    if (
        _git(repo, "rev-parse", "--verify", f"refs/heads/{local_branch}", check=False).returncode
        == 0
    ):
        local_branch = f"refresh-incoming-{token}-{uuid.uuid4().hex[:6]}"
    _git(repo, "checkout", "-b", local_branch)
    _git(repo, "add", "--", *changed)
    _git(repo, "commit", "-m", TITLE)
    refs = ["origin/main"]
    if open_pr is not None:
        refs.append("origin/" + open_pr["headRefName"])
    elif fixed_fetched:
        refs.append("origin/" + FIXED_BRANCH)
    for ref in refs:
        ancestor = _git(repo, "merge-base", "--is-ancestor", ref, "HEAD", check=False)
        if ancestor.returncode == 0:
            continue
        merge = _git(
            repo,
            "merge",
            "--no-commit",
            "--no-ff",
            "--no-edit",
            "-X",
            "ours",
            ref,
            check=False,
        )
        if merge.returncode != 0:
            raise PublishError(f"failed to integrate {ref}: {_safe(merge.stderr)}")
        restore_managed(repo, files)
        _git(repo, "add", "-A", "--", *MANAGED_SPECS)
        _git(repo, "commit", "--no-edit", "-m", f"docs: integrate {ref} into profile refresh")
    if _git(repo, "status", "--porcelain").stdout.strip():
        raise PublishError("working tree is not clean after preparing the publication")
    if open_pr is not None:
        target = open_pr["headRefName"]
        status = "PR_UPDATED"
    else:
        target = FIXED_BRANCH
        status = "PR_CREATED"
    if not is_safe_target(target):
        raise PublishError("refusing to publish to a non-automation branch")
    pushed = _git(
        repo, "push", "origin", f"HEAD:refs/heads/{target}", check=False
    )
    if pushed.returncode != 0:
        raise PublishError(f"git push failed: {_safe(pushed.stderr)}")
    if open_pr is not None:
        return {
            "status": "PR_UPDATED",
            "branch": target,
            "number": open_pr.get("number"),
            "url": open_pr.get("url"),
        }
    slug = repository_slug(repo)
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    run_url = f"{server}/{slug}/actions/runs/{os.environ.get('GITHUB_RUN_ID', 'unknown')}"
    body = (
        "Automated profile data refresh from `.github/workflows/update-traffic.yml`.\n\n"
        "This PR was created by a workflow using the repository `GITHUB_TOKEN`. "
        "Only the managed profile dataset, badges, language chart and READMEs are updated. "
        "It contains no credentials or raw API payloads. Review and normal CI/merge are required; "
        "the workflow does not auto-merge or bypass branch protection.\n\n"
        f"Workflow run: {run_url}"
    )
    try:
        url = create_pr_impl(repo, target, BASE, TITLE, body)
    except PublishError as exc:
        raise PublishError(
            f"{exc}; branch {target} was pushed. Open a pull request at "
            f"{compare_url(repo, target)}"
        ) from None
    return {"status": status, "branch": target, "url": url}


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Publish generated profile outputs through a pull request"
    )
    parser.add_argument("--repo", default=str(ROOT))
    args = parser.parse_args(argv)
    try:
        result = publish(args.repo)
    except (PublishError, OSError, ValueError) as exc:
        print(f"Profile update publication failed closed: {_safe(exc)}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    if result.get("status") == "BRANCH_CURRENT":
        print(
            "Owner action required: the automation branch is current but no open PR exists. "
            f"Open a pull request at {result['compare_url']}",
            file=sys.stderr,
        )
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
