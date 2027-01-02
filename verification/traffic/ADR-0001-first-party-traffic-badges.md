# ADR-0001: First-party GitHub repository traffic badges

- Status: accepted for implementation in this change (owner-authorized mission; see the linked task issue).
- Date: 2027-01-02 (UTC)
- Supersedes: the Komarev badge added in PR #11 for `altsun/altsun`.
- Related: [candidate audit and decision matrix](decision-matrix.md), [implementation and verification notes](README.md).

## Context

The profile previously showed a Komarev "Profile views" badge. Its implementation
increments a per-username counter when GitHub Camo fetches the badge image. That
is a count of badge requests, not GitHub profile page views, and it is not a
unique-person count. PR #11 correctly recorded that the external service cannot
be verified from this repository, but the visible label still said "Profile views".

GitHub's official REST Traffic API exposes repository traffic only:
`/repos/{owner}/{repo}/traffic/views`, `/traffic/clones`,
`/traffic/popular/referrers` and `/traffic/popular/paths`. There is no profile
page-view endpoint. Repository traffic is retained by GitHub for the last 14
days only and is reported in UTC; `views` and `clones` contain daily buckets,
while referrers and paths are top-10 aggregates for the same 14-day window.

## Decision

Replace the Komarev badge in both locale READMEs with static SVG badges generated
from a small native collector:

1. `scripts/update_traffic.py` calls only
   `GET https://api.github.com/repos/altsun/altsun/traffic/views` with API version
   `2026-03-10`. It uses the Python standard library only.
2. The collector validates the documented payload shape and UTC-midnight day
   buckets, then idempotently upserts each UTC day into
   `data/github-traffic.json`. Overlapping 14-day windows replace a day's value;
   they are never added. Same observation timestamp with different values is a
   conflict and fails closed. Older observations do not overwrite a day covered
   by a newer window; a missing old day may still be filled from an older
   snapshot without fabricating data.
3. The persisted dataset records:
   - provenance: provider, REST endpoint, API version, scope, window, timezone
     and retention note;
   - collection status: `fresh`/`stale`, last successful data update,
     `stale_since`, and a sanitized error code (never a response body or token);
   - the latest accepted window: start/end, number of observed days, total
     views and the API's window-level unique visitors;
   - daily aggregates: UTC date, views, unique visitors, observation timestamp;
   - totals: sum of observed UTC daily views, tracking start/through,
     observed days, missing days and a `complete` flag.
4. Outputs are derived only from the persisted dataset:
   - `Repo views · 14d` / `Lượt xem repo · 14 ngày` = latest window `count`;
   - `Unique repo visitors · 14d` / `Khách truy cập duy nhất · 14 ngày` =
     latest window `uniques` (GitHub's deduplicated window estimate, never the
     sum of daily unique counts);
   - `Repo views since tracking` / `Lượt xem repo từ khi theo dõi` = sum of
     observed UTC daily view counts since the first observed UTC day, shown only
     when every UTC day in that range was observed. A missing day is unknown and
     never zero. The badge is withheld while gaps exist.
   README captions state that these are repository page views for
   `github.com/altsun/altsun`, not profile page views, and show the last
   successful data update in UTC.
5. Static SVGs are served from `assets/traffic/{en,vi}/` in this repository
   (GitHub-hosted). README image URLs carry `?v=<data revision>` over the
   window/daily/totals payload so a metric change produces a new Camo URL. No
   API call is made when someone views a README, and badge fetches are not
   counted by GitHub Traffic API.
6. `.github/workflows/update-traffic.yml` is the single serialized refresh
   workflow: traffic runs every 6 hours, profile statistics run weekly and on
   manual dispatch, and both are published through one PR-only publisher. It
   runs tests and the verification checker, calls the collector, stages only
   managed files, creates or fast-forward updates an `automation/profile-refresh`
   branch, and opens/updates a PR for owner review and normal merge. It never
   pushes `main`, force-pushes or auto-merges, and it fails the run if the
   dataset is stale (API failure, missing credential with existing data, or
   older than 48 hours since the last persisted data update). The old
   `update-profile.yml` workflow was removed so two automation writers cannot
   race on `README.md` or retrigger each other from bot commits.
7. Credential split:
   - `secrets.TRAFFIC_TOKEN`: fine-grained personal access token limited to
     `altsun/altsun` with **Administration: read** (the documented permission
     for the Traffic API). It is used only by the collector.
   - default `GITHUB_TOKEN` with `contents: write` and `pull-requests: write`:
     push only the automation branch and create/update its PR; never push
     `main`, never bypass protection, never auto-merge.
   The docs do not make the workflow `GITHUB_TOKEN` sufficient for Traffic API;
   the workflow therefore does not fall back to it for traffic reads.

On error (401/403/429/5xx, network failure, malformed payload, conflict, or a
missing credential when an existing dataset is present), the collector keeps
last-known-good daily/window values, sets `stale`, records only a sanitized code
such as `http_403`, `missing_token` or `malformed_response:count_mismatch`, and
regenerates the badges from the unchanged values. README text marks the state
stale in both locales. Without a credential and without any existing dataset,
the collector fails before writing a placeholder. Repeated identical failures do not produce further file changes/commits;
a successful collection clears the stale state. Pre-collection tests and the
verification checker accept a valid last-known-good stale dataset, a first-run
stale placeholder with no window/last_success_at yet, and a valid dataset whose
since-tracking badge is hidden by missing days; freshness is enforced only by
the post-collection `--require-fresh` step so collection can resume and recover
after an outage. The checker CLI accepts the no-history placeholder as well as
stale/gap states; a zero-value window with no daily history shows a source-linked
caption without a fabricated start date and hides the since-tracking badge.

## Alternatives considered

| Option | Why not chosen |
| --- | --- |
| Keep Komarev | Counts badge/Camo requests, not profile page views or unique people; third-party data cannot be verified from this repository. |
| gayanvoice GitHub Action/template | Aggregates repository views as a "profile" badge, sums daily unique counts, conflates missing days with zero, requires a broad classic PAT, and the template repository lacks a LICENSE file. |
| jgehrcke/github-repo-stats | Sound core snapshot/dedup ideas but a Docker/pandas/Altair/Pandoc/Chrome reporting system with a broad PAT; excessive dependencies and operations for three badges. |
| Husseinfo/views-counter | A stale generated data repository using an old gayanvoice action, not a reusable implementation; no license. |
| musman550 dashboard | Large dashboard/AI optimizer/Pages/notifications scope; unpinned Python dependencies, classic `repo` PAT, zero/missing conflation and cross-repository unique sums. |
| yhype.me | Proprietary hosted service; its profile counter is a README tracking pixel that still increments on Camo fetches and has no unique identity; data retention is third-party. |
| Reuse only open-source badge renderer code | Adds a dependency and license/attribution surface for a trivial passive SVG; the native renderer is ~40 lines and fully tested. |

## Consequences and invariants

**Positive**

- Every displayed number has a first-party source, an explicit UTC scope and a
  documented aggregation method.
- No new Python package, service, database, Pages deployment or external asset.
- Data collection cost is one GitHub REST call per 6-hour run on a public
  repository's free standard runners.
- The dataset and outputs are deterministic for a given persisted dataset, which
  makes independent verification and rollback straightforward.

**Limits / negative**

- GitHub exposes only the last 14 days; history before the first successful
  snapshot is unavailable. Tracking starts at the earliest UTC day (up to 14
  days) present in the first successful snapshot, and this definition is shown
  in the README caption and dataset.
- GitHub profile page views remain unavailable. No claim about visitors to
  `github.com/altsun` is made.
- Unique visitors are a GitHub 14-day window estimate; they cannot be added
  across days or windows. No lifetime unique-visitor badge exists.
- GitHub can revise recent daily values; the latest accepted observation for a
  UTC day replaces the older one. Out-of-order snapshots older than the latest
  persisted observation do not overwrite it. Collection timestamps record the
  last change to a day/window; identical snapshots are no-ops so unchanged data
  does not create commits. A same-timestamp conflict fails closed.
- GitHub Camo caches images. The `?v=` revision changes whenever window/daily/
  totals data changes; GitHub's edge cache still controls delivery latency, and
  the README's last-update timestamp is the persisted data-update time, not a
  guarantee that every viewer has fetched the newest image.
- The scheduled workflow requires the owner to provision `TRAFFIC_TOKEN`.
  Without it, existing data is marked stale with values preserved and the run
  fails visibly; a first-ever run exits before writing. The stale marker reaches
  protected `main` only through a PR and normal merge. A PR created with the
  repository `GITHUB_TOKEN` has its `pull_request` workflows held in an
  approval-required state, so an owner must approve and merge; this workflow
  intentionally does not auto-merge. The repository currently reports
  `can_approve_pull_request_reviews=false`; if `gh pr create` is blocked, the
  workflow fails after pushing the automation branch and prints a compare URL
  for the owner to open the PR, without changing the setting or widening rights.
- The implementation reads only repository views. Clones, cloners, referrers
  and paths were inspected for scope but are deliberately not collected or
  shown.

**Invariants**

1. Each UTC day appears at most once in `daily`; overlapping snapshots replace,
   never add, a day.
2. `views_14d` and `unique_14d` come from the same latest accepted window and
   `unique_14d` is never a sum of daily uniques.
3. `views_since_tracking` is the sum of stored daily `views` for observed
   dates only; when any expected UTC date is absent, `complete` is false and the
   badge is not rendered.
4. A failure never changes window/daily/totals; it only sets stale metadata and
   keeps last-known-good badge values.
5. Persisted files are written via temporary file + `os.replace`; a file lock
   serializes read-modify-write across concurrent processes; the dataset is the
   source of truth and `--render-only` reconciles derived outputs after an
   interruption.
6. No secret, raw API payload, prompt, response or personal path is persisted or
   logged; only sanitized error codes are stored.
7. The public READMEs and SVGs never use a profile-page-view label/claim for
   repository traffic.

## Follow-up and operational acceptance

The reference implementation was the basis for `altsun/agent-ops#334`, which
records the reusable data/metric/automation principles in Agent Ops. No shared
centralized workflow is extracted while `altsun/altsun` is the only consumer;
any second consumer needs its own opt-in credential, preview/apply/rollback and
ownership review before rollout.

Operational acceptance is separate from the offline implementation evidence:
the repository currently has no configured branch protection/ruleset and no
`TRAFFIC_TOKEN` secret. The workflow was changed not to push `main`; a local
pre-receive control proves the publisher's only ref target is an automation
branch. Live GitHub ruleset behavior, the protected-branch PR approval flow and
a successful production collection with the real secret remain NOT RUN until
the owner provisions the secret and any desired protection. Hosted checks and
review must be fresh for the final PR HEAD.
