# GitHub repository traffic badges: implementation and verification

This directory contains the candidate audit, ADR, independent oracle and
verification harness for replacing the Komarev badge from PR #11 with
first-party GitHub repository traffic badges.

- [Candidate audit and decision matrix](decision-matrix.md)
- [ADR-0001: first-party GitHub repository traffic badges](ADR-0001-first-party-traffic-badges.md)
- [Publisher target invariant and verification rationale](publisher-verification.md)
- Independent oracle: [`oracle.py`](oracle.py)
- Bounded model check, mutation controls and artifact checks: [`check.py`](check.py)

## What is implemented

| File | Purpose |
| --- | --- |
| `scripts/update_traffic.py` | Standard-library collector, strict payload validator, idempotent UTC-day upsert, stale handling, atomic persistence and static SVG/README renderer. |
| `.github/workflows/update-traffic.yml` | Single serialized refresh workflow: traffic every 6 hours, weekly profile statistics, tests plus `check.py`, then a PR-only publisher. It never pushes `main`, never auto-merges, and fails the run when the traffic dataset is stale. |
| `scripts/publish_profile_update.py` | Validates that only managed profile outputs changed, refuses stale/unmanaged/ownership/race conditions, pushes only `automation/profile-refresh*` fast-forward refs and creates/updates the PR. |
| `tests/test_publish_profile_update.py` | Synthetic Git remote tests for no-op, PR creation/update, protected `main` negative control, existing PR reuse, stale base race, ownership/scope rejection, plus static workflow contract checks. |
| `data/github-traffic.json` | Persisted provenance, source window, UTC daily view aggregates, totals and collection status. |
| `assets/traffic/{en,vi}/*.svg` | Six static, passive SVG badges (three metrics × two locales), hosted in this repository. |
| `README.md`, `README.vi.md` | Permanent `TRAFFIC` block replacing the Komarev badge; localized alt text, captions, source link and last-update timestamp. |
| `tests/test_traffic.py` | Positive/negative controls for the 20 required behaviours, oracle differential tests, concurrency, interruption, redaction and artifact contracts. |
| `.github/workflows/profile-checks.yml` | Existing PR CI now runs both the full unittest suite and `verification/traffic/check.py`. |

No new runtime dependency, database, pages site, paid API, production
deployment or external counter is introduced.

## Source and provenance

The only collected endpoint is
`GET https://api.github.com/repos/altsun/altsun/traffic/views` with
`X-GitHub-Api-Version: 2026-03-10`. The dataset records the provider (GitHub),
REST endpoint, API version, documentation URL, repository scope, 14-day UTC
window and a retention note. It never stores a raw response body or token.

Official documentation used to derive the contract:

- [REST API endpoints for repository traffic](https://docs.github.com/en/rest/metrics/traffic)
- [Viewing traffic to a repository](https://docs.github.com/en/repositories/viewing-activity-and-data-for-your-repository/viewing-traffic-to-a-repository)
- [About anonymized URLs (GitHub Camo)](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-anonymized-urls)

The OpenAPI description lists exactly four traffic paths, all under
`/repos/{owner}/{repo}/`; no profile/user traffic path exists.

### Metric definitions and limits

| Displayed metric | Definition | Scope and caveats |
| --- | --- | --- |
| Repository views (14 days) | Latest accepted API window's `count` | Views of the repository page `github.com/altsun/altsun`. This is **not** views of the profile page `github.com/altsun`, not unique people, and not a badge request count. |
| Unique repository visitors (14 days) | Latest accepted API window's `uniques` | GitHub's deduplicated estimate for that 14-day window. It cannot be summed across days or windows; no lifetime unique badge is displayed. |
| Repository views since tracking | Sum of stored daily `views` for observed UTC days from `tracking_started` through `tracking_through` | `tracking_started` is the earliest UTC day in the first successful snapshot (GitHub supplies up to the prior 14 days). Every day in the range must be observed; when `missing_days > 0`, this badge is hidden and the caption explains that missing days are unknown, never zero. This is not lifetime traffic. |

Not displayed: GitHub profile page views (unavailable from GitHub; no official
endpoint), unique repository visitors over longer than 14 days (not additive),
badge image requests, repository clones, unique cloners, top referrers and top
paths. The clone, referrer and path endpoints were inspected live for scope; they
are not collected or persisted because they are not needed for the displayed
metrics and top-N overlapping snapshots should not be summed.

### Aggregation, ordering and stale state

- **UTC only.** API timestamps must match `YYYY-MM-DDT00:00:00Z`; the date is
  taken from the validated string, not from a local timezone conversion. Non-midnight,
  offset, duplicate and future day records are rejected.
- **Idempotent overlap.** Each daily record is keyed by UTC date. A later snapshot
  replaces that day's counts; it is never added to them. Replayed/same snapshots
  are byte-level no-ops.
- **No double counting.** The 14-day views badge uses the latest window total;
  the 14-day unique badge uses the latest window's top-level `uniques`; the
  since-tracking total adds each stored UTC date exactly once.
- **Out-of-order observations.** A snapshot whose window ends earlier (or the
  same window at an earlier observation timestamp) does not overwrite a day that
  is covered by the newer persisted window. It may fill a UTC date that has never
  been observed. Per-day observation timestamps also prevent older values from
  replacing newer ones.
- **Conflict.** Two different values for the same observation timestamp are
  rejected as `snapshot_conflict`; they are never silently combined.
- **Missing versus zero.** A day with an explicit `count: 0` and `uniques: 0`
  in a valid API breakdown is stored as zero. A day absent from the dataset is
  missing: totals record `missing_days`, `complete` is false and the
  since-tracking badge is withheld. Empty API breakdown with non-zero totals is
  malformed and rejected.
- **Stale handling.** On 401/403/429/5xx, network error, malformed payload or
  snapshot conflict, the collector keeps all last-known-good window/daily/totals
  values, sets `collection.status = stale`, records a sanitized error code and
  `stale_since`, and regenerates badges from the unchanged values. README text
  marks the state stale. Repeated identical failures are no-ops. A successful
  collection clears stale metadata. The scheduled workflow fails after committing
  a stale marker, and `--require-fresh` also fails if the last persisted data
  update is older than 48 hours.

### Badges, Camo and "last updated"

Static SVGs are served from this repository; viewing a README does not call the
GitHub API and is not measured by GitHub Traffic API. README image URLs use
`?v=<12-hex data revision>`, a SHA-256 prefix over the window/daily/totals data,
so any metric change produces a new URL for Camo to fetch. GitHub Camo can still
serve a cached image for a period and its TTL is outside this repository's
control; the README caption and dataset expose the persisted last successful data
update time in UTC. Camo fetches of these static badges do not change the
displayed traffic metrics.

## Credential and owner setup

Fine-grained token documentation for the Traffic API requires repository
permission **Administration: read**. Classic tokens use the broader `repo`
scope. The workflow's default `GITHUB_TOKEN` is not assumed to have this
permission (see live probe below).

Owner action required once in `altsun/altsun`:

1. Create a fine-grained personal access token whose resource owner is
   `altsun`, with repository access **only** to `altsun/altsun`.
2. Grant repository permission **Administration: read**. Do not grant unrelated
   write permissions. (Metadata read is implicitly available.)
3. Add it as an Actions repository secret named `TRAFFIC_TOKEN`.
4. Do not put the token in a file, issue, PR body, workflow literal or log.

The workflow uses `TRAFFIC_TOKEN` only in the collect step. The default
`GITHUB_TOKEN` has `contents: write` to push only the automation branch and
`pull-requests: write` to create or update the refresh PR; it does not push
`main`. Without `TRAFFIC_TOKEN`, an existing dataset is marked stale with the
sanitized error `missing_token` while its window/daily/totals remain
last-known-good, and the workflow exits as a failed configuration run. A first
collection with no dataset exits with status 2 before writing a placeholder.
After the owner provisions the secret, the next scheduled or manual run can
recover. The workflow never falls back to `GITHUB_TOKEN` for the Traffic API.

A PR created with the repository `GITHUB_TOKEN` produces `pull_request` workflow
runs in an approval-required state on GitHub; the owner must approve those runs
and merge with a normal merge commit. The refresh workflow does not auto-merge,
force-push, bypass branch protection or widen its token to obtain push rights
to `main`.

At the time of writing, GitHub reports
`GET /repos/altsun/altsun/actions/permissions/workflow` as
`{"default_workflow_permissions":"read","can_approve_pull_request_reviews":false}`.
That repository setting blocks `GITHUB_TOKEN` from creating or approving pull
requests; this change does not alter the setting. If `gh pr create` fails for
that reason, the publisher has already pushed only the automation branch and
reports a compare URL for the owner to open the PR manually. A subsequent run
with no open PR and the same branch contents reports `BRANCH_CURRENT` and the
same compare URL instead of creating duplicate branches.

### Live GITHUB_TOKEN probe

The temporary probe workflow was run against commit `4b43358e33ccaeb7ae23564e48a8835b967518e8`
on the PR branch (GitHub Actions run
[53332988691](https://github.com/altsun/altsun/actions/runs/53332988691)).
With only `permissions: contents: read`, the default `GITHUB_TOKEN` received
**HTTP 403** from `GET /repos/altsun/altsun/traffic/views` using the same
`X-GitHub-Api-Version: 2026-03-10` header. The probe printed only the status
code and no response body or token. This confirms the documented permission
requirement and why the collector must use the owner-provisioned
`TRAFFIC_TOKEN`; the temporary probe workflow was removed from the final PR
head.

## Verification evidence

The repository uses Agent Ops' risk-based verification policy. This change is
classified **L3 (High)** because it contains a persistent data pipeline,
idempotency/concurrency invariants, credential handling, stale/error behaviour
and public metric claims. Required methods: targeted unit/integration tests with
positive and negative controls, an independent oracle, bounded formal model
checking, mutation controls, offline synthetic fixtures and Windows/Linux
regression. Live integration uses the owner-authorized Traffic API read; no paid
API, secret exposure or production deployment is involved.

The four evidence kinds are kept separate below.

### 1. Implementation verification (offline, synthetic fixtures)

Command:

```sh
python -B -m unittest discover -s tests -v
```

Coverage in `tests/test_traffic.py` and the updated profile contract:

| # | Required control | Evidence / result |
| --- | --- | --- |
| 1 | Overlapping snapshots | `test_oracle_matches_overlapping_upsert_once`, `test_14_day_rolling_window_replaces_overlap`; PASS |
| 2 | Duplicate records | `test_duplicate_records_are_rejected`; duplicate UTC dates rejected; PASS |
| 3 | Snapshot replay | `test_snapshot_replay_and_same_data_are_idempotent`; byte-level no-op; PASS |
| 4 | UTC day boundaries | `test_utc_day_boundaries_and_rejected_non_midnight`; midnight Z accepted, other offsets/times rejected; PASS |
| 5 | 14-day rolling window | `test_14_day_rolling_window_replaces_overlap`; window shifts, old day retained once in history; PASS |
| 6 | Out-of-order observations | `test_out_of_order_observation_does_not_overwrite_newer` + model check; older snapshot cannot overwrite newer covered days, may fill a missing old day once; PASS |
| 7 | Missing dates | `test_missing_dates_are_unknown_and_hide_since_tracking_badge`; gaps counted, since-tracking badge hidden; PASS |
| 8 | Zero versus missing | same test: explicit zero day stored and closes the gap; absent day stays missing; PASS |
| 9 | Malformed API response | `test_malformed_api_responses_are_not_zero`; 11 malformed shapes rejected/preserve last-known-good; PASS |
| 10 | API 401/403/429/5xx | `test_http_statuses_mark_stale_and_keep_last_known_good`; all mapped to stale + code, values unchanged; PASS |
| 11 | Stale handling | same test plus `test_recovery_clears_stale_and_repeated_failures_do_not_commit` and `test_stale_after_threshold`; PASS |
| 12 | Interrupted update / atomic persistence | `test_interrupted_persistence_leaves_no_torn_file_and_recovers`; fails at every replacement index, no torn files/temp files, `render_only` reconciles; PASS |
| 13 | Concurrent updates | `test_concurrent_updates_keep_both_observations`; two OS processes serialized by lock, both days retained; PASS |
| 14 | Secret redaction | `test_secret_is_never_written_or_logged`; synthetic token absent from all files and stdout/stderr; PASS |
| 15 | Bilingual metric naming | `test_bilingual_naming_no_profile_claim_and_badge_values`, `test_profile.test_repository_traffic_block_is_bilingual_and_permanent`; EN/VI labels/alts/captions; PASS |
| 16 | Unique visitor aggregation | `test_unique_visitors_use_window_uniques_not_daily_sum`; window 3 vs daily sum 14; PASS |
| 17 | Prevention of false profile-view claims | forbidden-claim checks in artifact/README/badge checks; no `Profile views`/`Lượt xem hồ sơ`/Komarev in READMEs; PASS |
| 18 | Badge values match persisted dataset | `test_bilingual_naming_no_profile_claim_and_badge_values`, `ActualRepositoryContractTests.test_actual_dataset_badges_and_readmes_match`; both locales and all files; PASS |
| 19 | Unchanged data no redundant commit | replay/same-data and repeated-failure tests assert `changed == []` and identical bytes; PASS |
| 20 | Windows/Linux regression | see platform section below; PASS on both |

Additional controls: passive-SVG/no-external-reference check, CRLF/LF preservation,
statistics-partition preservation, missing-marker fail-closed, missing credential
fail-closed, `render_only` reconciliation and actual committed artifacts.
Preflight checks deliberately accept a structurally valid last-known-good
`stale` dataset, a first-run `stale` placeholder with no window/
`last_success_at` yet, and a valid dataset with missing days (hidden
since-tracking badge) so a later collection can recover; freshness is enforced
only by the post-collection `--require-fresh` step. The regression
`test_stale_and_incomplete_last_known_good_artifacts_pass_preflight` covers all
three states, including executing the real checker CLI (`main(["--root", ...])`)
on the empty first-run placeholder so preflight cannot crash before collection
(see resolved review findings on PR #13). A zero-value API window with no UTC
daily history renders a source-linked caption without a `None` date and hides
the since-tracking badge; `test_zero_value_empty_window_has_no_none_caption`
covers that state.

### 2. API contract verification

- Official docs + OpenAPI path enumeration: exactly four traffic paths, all
  repository-scoped; no profile traffic endpoint. See [decision matrix](decision-matrix.md).
- Payload validation is based on documented fields (`count`, `uniques`, `views`
  with `timestamp`, `count`, `uniques`), UTC-midnight alignment and 14-day
  bounds; malformed shapes are rejected before persistence.
- Live owner-authorized calls on 2027-01-02 returned 14 daily buckets for
  `2026-12-19..2027-01-01`: views `count=23`, `uniques=4`, daily counts summing
  to 23 and daily uniques summing to 7; clones `count=315`, `uniques=147`,
  daily uniques summing to 170; referrers returned one row; paths returned ten
  rows. This live observation confirms why unique visitors must not be summed.

### 3. Metric semantic verification (independent oracle)

The oracle in `oracle.py` does not import the implementation. It takes the full
event history and uses a batch rule: for each UTC day choose the observation at
the greatest collection timestamp; for the window choose the latest snapshot;
compute totals by summing unique UTC dates; treat absent days as missing. Expected
badge values, labels and alt text are literal expectations in the oracle. The
implementation is compared against it in unit tests and in `check.py`.

### 4. Formal / bounded verification and mutation controls

Command:

```sh
python -B verification/traffic/check.py
```

Observed results on the tested revision:

- Bounded exhaustive differential model: **4,439 sequences**, **4,439 matched**,
  0 mismatches, 0 errors, **73 distinct final states**. Domain: 16 synthetic
  snapshot variants over three UTC days (overlap, zero, two-day windows,
  single-day windows, collection order permutations, failure events), sequences
  of length 0–2 over snapshots+failures and length 3 over snapshots. This is a
  bounded model check, not an unbounded proof of Python or GitHub.
- Non-vacuity witnesses were reachable for overlap, replay, out-of-order
  observations, missing gap, explicit zero day, stale state and stale→fresh
  recovery. Same-timestamp conflict and newer identical snapshot no-op controls
  passed.
- Mutation controls on real source text (each killed for the intended reason):
  **5/5 killed, 0 survived** — double-counting overlap, mislabeling as profile
  views, summing daily unique counts, treating missing dates as complete/zero,
  and letting out-of-order values overwrite newer ones.
- Artifact negative controls: **5/5 rejected, 0 falsely accepted** — repository
  claim renamed to profile views, wrong SVG value, missing Vietnamese badge,
  dataset total mismatch, and reintroduced Komarev badge. The valid committed
  artifact set is accepted (FP = 0, FN = 0 in this finite 6-case truth table for
  artifact acceptance; this is not a population accuracy estimate).
- The bilingual deterministic truth tables (README block presence/placement and
  the existing profile contract) accept only the intended states: no
  false-positive or false-negative states in those finite domains.

A bounded model/mutation result is evidence about the specified model and the
tested source mutations, not a proof that every possible runtime environment,
GitHub response, filesystem failure or reviewer interpretation is covered.

### 5. Live integration verification

- **Performed:** owner-authorized Traffic API read on 2027-01-02; initial
  collection using the same `scripts/update_traffic.py` produced
  `data/github-traffic.json` with window `2026-12-19..2027-01-01`, 14 observed
  UTC days, `views_14d=23`, `unique_14d=4`, `views_since_tracking=23`, and all
  six SVGs plus both README blocks. Outputs were re-verified offline against the
  persisted dataset.
- **Performed:** live probe of the default Actions `GITHUB_TOKEN` against the
  Traffic endpoint (see probe section above).
- **Not performed (requires provisioning):** a successful scheduled/manual
  workflow run using `secrets.TRAFFIC_TOKEN`. Re-checked on 2027-01-03
  (Asia/Saigon): `GET /repos/altsun/altsun/actions/secrets` returned
  `{"total_count":0,"secrets":[]}`; no `update-traffic.yml` run existed yet.
  This is the known owner action / merge-time operational prerequisite. No
  claim is made that scheduled collection already ran in GitHub Actions.

### 6. Operational acceptance controls

Implementation acceptance is kept separate from the operational state below.

| Acceptance item | Evidence at this revision | Status |
| --- | --- | --- |
| Automation compatible with branch protection that blocks direct `main` pushes | No workflow `git push`; the publisher accepts only `automation/profile-refresh*` refs; `test_protected_main_rejects_direct_push_and_accepts_automation_branch` proves a local pre-receive hook rejects a direct `main` push while the automation branch succeeds. GitHub currently reports no rulesets (`[]`) and no classic protection (`404`); settings were not changed. | **PASS synthetic / NOT APPLICABLE live** — no live GitHub protection exists to observe. |
| Traffic vs profile-statistics writer conflict | `update-profile.yml` removed; `update-traffic.yml` is the single serialized job with one concurrency group, no `push` trigger, and one publisher branch/PR. `test_single_serialized_pr_only_workflow_contract` checks the workflow text. | **PASS offline**; live concurrent scheduled runs NOT RUN. |
| Missing `TRAFFIC_TOKEN` recovery | First-ever collection exits 2 before writing; existing data becomes `stale` with `missing_token` while window/daily/totals stay unchanged; a later successful collection clears stale. `test_network_and_missing_credential_behaviour`, `test_missing_credential_stales_existing_last_known_good_and_recovers`. | **PASS offline**; live secret provisioning remains an owner action. |
| Expired token / 401, 403, 429 / 5xx / network failure | `test_http_statuses_mark_stale_and_keep_last_known_good`, `test_network_and_missing_credential_behaviour`, `test_recovery_clears_stale_and_repeated_failures_do_not_commit`. | **PASS offline**; live provider failures NOT RUN. |
| Stale display in both locales | Stale API and missing-token tests assert the rendered `stale` marker in `README.md` and `README.vi.md`; the artifact checker accepts the valid stale last-known-good state. | **PASS artifact**; stale marker on protected `main` appears only after its refresh PR is merged. |
| Last-known-good preservation and atomic recovery | Full unittest suite plus `check.py`: failure statuses retain window/daily/totals, interrupted writes leave no torn file, concurrent processes retain both observations. | **PASS offline**; real runner interruption NOT RUN. |

### 7. Windows / Linux regression

Tested exact commands:

```sh
# Windows Python 3.12.0
python -B -m unittest discover -s tests -v
python -B -O -m unittest discover -s tests -v
python -B verification/traffic/check.py
python -B -O verification/traffic/check.py

# WSL Ubuntu-22.04 Linux Python 3.10.12
python3 -B -m unittest discover -s tests -v
python3 -B verification/traffic/check.py
```

Results: Windows normal and `-O`: **66/66 unittest PASS** and `check.py` PASS.
WSL Ubuntu-22.04 Linux Python 3.10.12: **66/66 unittest PASS** and `check.py`
PASS. No skips. Hosted Linux CI uses Python 3.12 and runs the same unittest and
check commands via `.github/workflows/profile-checks.yml` (results are recorded
on the PR).

### Visible UI / screenshot evidence

**NOT APPLICABLE — documentation/static asset change.** This modifies Markdown
README content and passive SVG files; there is no application UI, runtime state,
viewport-controlled layout or interactive behaviour to screenshot with synthetic
data. GitHub's Markdown/Camo renderer is outside this repository and its live
rendering is recorded as an unverified external property rather than claimed as
passed. Structural assertions cover badge names, values, placement, localization
and forbidden claims. This follows the existing profile documentation PR
practice (PR #11 recorded the same limitation for a Markdown badge change).

## Operations, cost and rollback

- Schedule: every 6 hours at minute 23 UTC (`23 */6 * * *`) plus
  `workflow_dispatch`. Public repository standard GitHub-hosted runners are free;
  one REST call per run (~4/day, ~120/month), far below the 5,000/hour API rate
  limit. Storage: one JSON dataset (~3 KB) and six SVGs (~4–5 KB total). No
  database, Pages, paid API, external counter or deployment.
- Schedule: traffic every 6 hours at minute 23 UTC plus profile statistics on
  Monday at 00:00 UTC and manual `workflow_dispatch`. Both writers now live in
  one workflow with concurrency group `profile-refresh` (no cancellation), so
  they cannot race each other on `README.md`. The removed `update-profile.yml`
  no longer pushes directly to `main` or triggers from commits it creates.
- The publisher stages only `data/github-traffic.json`, `assets/traffic/*.svg`,
  `assets/languages.svg`, `README.md` and `README.vi.md`. It refuses unmanaged
  paths, stale checkouts where `main` changed managed files during the run,
  multiple automation PRs, non-bot or cross-repository PRs, and non-fast-forward
  pushes, including an existing automation branch containing unmanaged paths.
  It validates the existing branch scope, then creates or fast-forward updates
  the fixed `automation/profile-refresh` branch (an unchanged branch reports
  `BRANCH_CURRENT` and its compare URL instead of creating another branch) and
  asks the owner to review and merge the PR. No direct push to `main`,
  force-push or auto-merge is used.
- If the API fails, last-known-good values remain in the dataset and badges; the
  stale marker is rendered in both locales and published through the PR. The
  workflow run fails after publishing. The stale marker becomes visible on
  `main` only after the PR is merged, so branch protection with required review
  means stale publication is intentionally reviewer-gated. If the scheduled job
  is disabled entirely, the README timestamp shows the age of the last data
  update and no fabricated zero is shown.
- Rollback: close the refresh PR, or revert a merged refresh with a normal
  revert commit; preserve the last-known-good dataset/badges. The collector never
  force-pushes. Disabling the workflow stops collection without removing
  committed history. Existing automation branches are retained (Agent Ops Phase 1
  cleanup remains read-only and separately authorized).
- Post-merge cleanup follows the Agent Ops Phase 1 rule: this change creates no
  automatic branch/worktree deletion and no force-push. Candidate refs/worktrees
  are retained and reported rather than deleted.

## Unverifiable claims and remaining limits

- GitHub profile page views: unavailable from GitHub REST API; not displayed and
  not claimed.
- GitHub's internal unique-visitor deduplication algorithm/population and any
  identity-level visitor facts: not observable; only the API's returned
  aggregate is reported.
- GitHub's exact Camo cache TTL and every viewer's rendered freshness: not
  controlled or proven here.
- Historical traffic before the first successful snapshot: unavailable; never
  extrapolated or fabricated.
- The live scheduled Actions path with `TRAFFIC_TOKEN`, live GitHub PR/check
  approval behavior under branch protection, and live GitHub Markdown/Camo
  rendering remain outside offline verification. The owner must provision the
  secret; the synthetic protected-`main` pre-receive and PR publisher tests prove
  only the local Git contract, not GitHub ruleset/runtime behavior. Hosted
  CI/review evidence must be refreshed for the final HEAD.
