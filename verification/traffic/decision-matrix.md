# Candidate audit: GitHub traffic/profile analytics

Audit date: 2027-01-02 (UTC). Scope: public source, licenses, workflows and
dependencies of the candidates below. The candidate repositories were cloned
shallow into a separate audit directory and read; none of their code was
executed and no credentials were sent to third-party services.

The audited default-branch revisions were:

- `antonkomarev/github-profile-views-counter` — `605c409deff5ac602ef3582bfc8a593426e5e511`
- `gayanvoice/github-profile-views-counter` — `dbd2b26489e3f792d3c7d2eb8055f546d346d83c`
  (its delegated action `gayanvoice/github-profile-views-counter-action` tag 5.0.0 — `2d855d44a247dbe33388f16082e3848e99304a24`)
- `jgehrcke/github-repo-stats` — `ff48771cbb4324c3b77490bbfc26d6a5f3831cdb`
- `Husseinfo/views-counter` — `832d89afeafe59ce727dbe5978824099c91cf446`
- `musman550/github-traffic-analytics-dashboard` — `bb89ec34885e22249e7f52ae93cc81d6279fb0dc`
- `yhype.me` — hosted service, public pages fetched 2027-01-02; no public source repository was found.

## Decision matrix

| Candidate | Provenance and metric semantics | Correctness, deduplication and retention | Security, dependencies, license, maintenance | Cost and integration fit | Decision |
| --- | --- | --- | --- | --- | --- |
| **Komarev** (`antonkomarev/github-profile-views-counter`) | Badge request counter hosted at `komarev.com`. `public/index.php` increments only when the request User-Agent starts with `github-camo`; one counter per username shared by every embed. | Counts rendered/proxied badge requests, including reloads and automated fetches; no unique-visitor identity, no deduplication, no day boundaries. `base` adds an arbitrary offset. Retention/reset are service-owned and not verifiable from this repository. The README itself calls it page hits, not unique visitors. | MIT. PHP 8.1 with Composer deps `badges/poser 3.1.1`, `vlucas/phpdotenv 5.6.2`, `webmozart/assert 1.11.0`; reviewed source contains no malware indicators. Last default-branch commit 2025-09-22; 5,099 stars. Hosted service is free. | No GitHub API token needed by the user, but data is third-party and cannot be independently audited; GitHub Camo caching and reloads make the number non-reproducible. | **Reject/replace.** It does not measure GitHub profile page views or unique people; the PR #11 `Profile views` label overstated it. |
| **gayanvoice** (template + action) | Workflow delegates to `gayanvoice/github-profile-views-counter-action@5.0.0`. The action calls `GET /repos/{owner}/{repo}/traffic/views` per configured repository (`src/helper/octokit/request-octokit.js`) and commits JSON caches, SVG/PNG charts and Markdown to the data repository. | Repository traffic, not profile page views. The profile badge sums repository view counts across configured repositories. Monthly/summary totals add daily unique counts (`src/core/record.js`, `src/helper/cache/summary-cache.js`), which overcounts unique visitors; week/month caches synthesize zero entries for absent days (`record.createDailyRecord`); date getters use local-time `Date` methods. Cache commits are the storage. | README requires a classic PAT `INSIGHTS_TOKEN` with `repo`+`workflow` scopes. Workflow references mutable action tags (`@5.0.0`, `actions/checkout@v7.0.1`). Main repo has no `LICENSE` file (README claims MIT); action repo has an MIT template file with `Copyright (c) 2019 GitHub Actions`. Bundled Node dependencies. 138 stars; last main commit 2026-10-04. | Public Actions are free, but every configured repo consumes calls and chart generation; requires broad PAT. | **Reject.** Misleading metric label, unique-visitor bug, zero/missing conflation, license ambiguity and broad token. |
| **jgehrcke/github-repo-stats** | GitHub Traffic API views, clones, referrers and paths plus stars/forks. Each run stores a 14-day snapshot fragment in a data branch, then aggregates and renders HTML/PDF. | Reports repository traffic and daily unique visitors per day; does not claim profile views. Overlap is deduplicated by `groupby(timestamp).max()` in `analyze.py` with a documented boundary-cutoff rationale; a missing dataset exits rather than inventing zero. No lifetime unique sum. | Apache-2.0. Docker action with `python:3.10-slim-buster`, unpinned apt/Google Chrome, pinned Python deps (`pandas==2.1.1`, `PyGitHub==1.55`, `altair==4.2.2`, plus Selenium/webdriver-manager); PAT with `repo` scope; `entrypoint.sh` embeds the token in git URLs under `set -x` (relies on platform masking). Last release v1.4.2 (2022); last commit 2026-07-10; 396 stars. | Free but heavy: Docker, pandas, Altair, Pandoc, headless Chrome, GitHub Pages, PDF artifacts. | **Reject for this repository.** Correct core semantics but far more infrastructure and supply-chain surface than a profile badge needs. Design lessons reused: idempotent daily snapshots and explicit overlap handling. |
| **Husseinfo/views-counter** | A generated data repository using the gayanvoice action `@3.0.0`; `config.json` tracks four repositories. | Same gayanvoice semantics: repository views, summed uniques, zero-filled missing days. Not a reusable implementation; it is one user's output repository. | No `LICENSE` file. Workflow still pins `actions/checkout@v2.3.4`, `actions/setup-node@v2.1.5` with Node 14.17.0. Daily bot commits; cache data is marked ODbL in its README. | Free but stale and unmaintained. | **Reject.** Not a tool, outdated runtime, unlicensed, inherits metric defects. |
| **musman550/github-traffic-analytics-dashboard** | Daily GitHub Actions collector for all public owned repositories using Traffic API views/clones/referrers/paths plus stars/forks; static GitHub Pages dashboard; optional AI metadata optimizer, alerts and many provider integrations. | Per-repo 14-day unique count comes from the latest window (correct), and its FAQ warns against summing uniques. However `merge_days` removes zero-valued days, and `aggregator.py` fills missing days with zero (`agg.get(d, [0, 0, 0, 0])`), conflating missing with zero and undercounting `views_all` across gaps. Portfolio unique totals sum per-repo unique counts across repositories (overlap not deduplicated). | MIT. `requests>=2.34.2` and `Pillow>=13.0.0` are unpinned; uses a classic `GH_PAT` with `repo` scope; many optional AI/Telegram secrets; optimizer edits repository metadata and opens/auto-merges README PRs. Workflow actions are SHA-pinned. Created 2026-11-14; 0 stars; active in Dec 2026. | Free core, but 45-minute collector, Pages, AI providers and optional paid services; large complexity and write scope beyond profile badges. | **Reject full integration.** Useful ideas only (static JSON + stale warning); not minimal and has missing/zero and portfolio-unique defects. |
| **yhype.me** | Hosted proprietary service by Anton Komarev. Profile "views" are an invisible tracking pixel in the profile README; repository traffic comes from a GitHub App. | FAQ states profile counter increments whenever GitHub's Camo server messages the service; reloads increment, and the original visitor cannot be identified. Its own FAQ says GitHub "has no personal profile statistics." Repository data is first-party API data while held by the service, but retention and display are service-owned and not verifiable from this repository. | No public source or license found; requires GitHub sign-in and GitHub App installation; third-party availability, pricing and privacy terms can change. | Free to use, but not self-hostable and creates an external runtime dependency. | **Reject as the replacement.** Still not official GitHub profile page views; data provenance/retention cannot be independently audited here. |
| **Native implementation (selected)** | `GET /repos/altsun/altsun/traffic/views` from GitHub REST API, API version `2026-03-10`. Only repository `altsun/altsun` traffic is collected; profile page views are documented as unavailable. | Static SVG badges from persisted UTC daily aggregates. Latest 14-day window powers views and unique visitors; unique visitors use the API's window-level `uniques`, never a sum of daily uniques. Since-tracking totals sum each observed UTC day once and are hidden when missing days exist. Overlap is an idempotent upsert; stale state preserves last-known-good. | Standard-library Python only; least-privilege fine-grained PAT `Administration: read` on this repository only, stored as secret `TRAFFIC_TOKEN`; push uses `GITHUB_TOKEN` with `contents: write`. No third-party code or service at render time. | Free on GitHub Actions for a public repository; one API call per run (every 6 hours); a few KB of data/SVGs; no Pages/app/database. | **Select.** Smallest solution with first-party provenance, explicit limits and independent verification. |

## Endpoint scope verified against official documentation and live calls

Official documentation: [REST API endpoints for repository traffic](https://docs.github.com/en/rest/metrics/traffic),
[Viewing traffic to a repository](https://docs.github.com/en/repositories/viewing-activity-and-data-for-your-repository/viewing-traffic-to-a-repository),
[About anonymized URLs / GitHub Camo](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/about-anonymized-urls).

Live read-only calls by the repository owner on 2027-01-02 (UTC) returned:

| Endpoint | Observed shape/scope | Badge use |
| --- | --- | --- |
| `/repos/altsun/altsun/traffic/views` | 14 UTC-midnight buckets (2026-12-19 through 2027-01-01), plus `count` and `uniques`. `count` equaled the sum of daily view counts (23); top-level `uniques` was 4 while daily unique counts summed to 7. | `views_14d` = window `count`; `unique_14d` = window `uniques`; daily view counts feed the since-tracking total. |
| `/repos/altsun/altsun/traffic/clones` | 14 UTC-midnight buckets, plus `count`/`uniques`. `count` 315 equaled daily sum; top-level `uniques` 147 differed from the daily unique sum 170. | Not displayed. Full clones, not fetches; unique cloners are a 14-day window metric and are not additive. |
| `/repos/altsun/altsun/traffic/popular/referrers` | Top 10 referrers over the last 14 days, fields `referrer`, `count`, `uniques`. Observed 1 row. | Not displayed or persisted; top-N snapshots overlap and cannot be summed into lifetime counts. |
| `/repos/altsun/altsun/traffic/popular/paths` | Top 10 contents over the last 14 days, fields `path`, `title`, `count`, `uniques`. Observed 10 rows. | Not displayed or persisted; path strings are not needed for the metric contract. |

The official API description contains only four traffic paths, all under
`/repos/{owner}/{repo}/`; there is no user/profile traffic endpoint. Therefore
GitHub profile page views are **unavailable** from the GitHub REST API and are
not displayed or inferred by this implementation.

## Method and limits of this audit

- Repository code was inspected, not executed. License, dependency and
  maintenance facts come from GitHub repository metadata and the checked-out
  files at the revisions above.
- Marketing claims were treated as claims; conclusions cite implementation
  files or official GitHub documentation.
- The live endpoint probe used the owner's existing authorized GitHub token and
  printed only shapes/aggregates; no raw response payload or credential was
  committed.
- Availability and behavior of third-party services are observations at the
  audit time, not guarantees.
