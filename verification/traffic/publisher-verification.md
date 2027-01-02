# Publisher target invariant and verification rationale

This document records the focused publisher verification for the non-live
portion of `altsun/altsun#16`.

## Invariant

The profile update publisher (`scripts/publish_profile_update.py`) may push only
a fast-forward update to a ref that:

1. matches `^automation/profile-refresh(?:-[A-Za-z0-9._-]+)?$`; and
2. is not the base branch (`main`).

The current workflow targets the fixed `automation/profile-refresh` branch and
reuses it with a normal fast-forward update. It has no force-push path, no
direct `main` push path and no auto-merge path. Existing automation branches
are scope-checked against `main` before reuse; a branch containing unmanaged
paths fails closed.

## Controls

| Control | Evidence |
| --- | --- |
| Direct `main` push rejected while automation branch accepts | `tests/test_publish_profile_update.py::test_protected_main_rejects_direct_push_and_accepts_automation_branch` (synthetic bare remote with pre-receive hook) |
| Target predicate accepts automation refs and rejects `main`, `refs/heads/main`, traversal-like and empty values | `test_safe_target_predicate_positive_and_negative_controls` |
| Even if the fixed target constant and branch regex are synthetically mutated to admit `main`, the explicit `target != BASE` guard rejects before push | `test_mutated_target_policy_still_rejects_main_before_push` |
| Repeated fresh runs reuse the same fixed branch with fast-forward ancestry; identical content returns `BRANCH_CURRENT`; owner-opened PR is updated on the same branch; `main` is unchanged | `test_repeated_runs_reuse_fixed_branch_and_identical_content_is_current` |
| Unmanaged files in the existing automation branch fail closed without branch mutation or PR creation | `test_unmanaged_file_on_automation_branch_fails_closed` |
| A base `main` managed-output change during the run fails closed | `test_main_managed_change_during_run_fails_closed` |
| A branch that is already current reports the compare URL and exit code 3 instead of creating duplicate branches | `test_branch_current_without_open_pr_reports_owner_action`, `test_main_reports_owner_action_exit_code_for_branch_current` |
| No force-push or direct-push text/path in workflow or publisher | `WorkflowContractTests`, `test_publisher_source_has_no_force_push_path` |

The publisher tests run against real temporary Git repositories and a bare
synthetic remote; the workflow contract tests are static checks. None of these
controls executes a live GitHub PR create/update or real branch protection.

## Why a separate formal/bounded model is not added

The ref-target policy is a finite, explicit predicate (`target != main` plus a
single anchored branch regex) enforced immediately before the only push. A
separate bounded model of that constant/regex decision would duplicate the
predicate and would not establish GitHub service behavior, runner execution,
branch-protection enforcement or live PR permissions. The actual Git operations
are exercised against synthetic remotes, including a pre-receive hook that
rejects `main`; mutation controls target the target constant and regex. This
deterministic set is the smallest verification that closes the non-live
ref-target risk without introducing a framework.

Residual gap: live GitHub-facing PR creation/update, real rulesets and live
credential/API behavior remain **NOT RUN** until the owner provisions
`TRAFFIC_TOKEN` and resolves the PR-creation path. They stay tracked by
`altsun/altsun#16` and are not claimed as PASS here.
