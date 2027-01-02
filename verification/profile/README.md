# Profile refresh verification

Run from the repository root with Python 3.12:

```sh
python -m unittest discover -s tests -v
```

**Invariants.** The weekly statistics updater may change the contents of one
and only one marker pair in the actual README. It must preserve all text before
and after the pair and be idempotent for unchanged stats. The SVG has no
executable tags, event attributes, external references, or missing title or
description references within its checked subset.

**Method and result.** The verifier uses an independent regex partition
instead of the updater's splitter. It exhaustively checks the actual README
with 2 newline styles × 4 bounded language inputs × 3 PR counts = 24 cases.
Three negative controls (banner path overwritten, footer overwritten, duplicate
marker) are rejected. The checked-in statistics block was also compared with the
prior main version and is unchanged. The banner was rendered locally at
920 px and 360 px and inspected for clipping and legibility.

**Limits.** This covers the finite fixtures and the current static assets; it
does not prove GitHub's Markdown renderer or live GitHub API responses. The
external project links and numerical statistics retain their own provenance.

**Bilingual profile.** The same test command checks reciprocal language
navigation, shared project and badge links, localized headings and the PNG
header. A bounded model exercises all 16 combinations of correct/broken
navigation, statistics ownership, shared badge path, and locale separation.
Only the intact combination is accepted; missing language links, copied
statistics markers, missing assets, and merged language sections are negative
controls. The existing 24 statistics rewrite cases still check the real
English README and ensure the weekly job cannot rewrite the badge or links.
This verifies structure, not translation quality or GitHub rendering.

**Donor artwork (L1).** Both locale pages must identify a donation and never
present it as membership. Run the command above: the bounded 2×2 claim model
accepts the donor-only wording once and rejects three states with an injected
membership claim. The earlier 16 navigation, marker, and asset states still
pass their expected decisions. The oracle comes from the two independent
locale requirements. This verifies the specified strings and paths, not
arbitrary paraphrases, GitHub rendering, or anyone's account status.

**AI team (L1 documentation-only).** Both locale pages introduce Mana (ChatGPT
Dot) and Clare (OpenClaw) as AI collaborators rather than human employees,
with the specified distinct roles before Projects and outside the generated
statistics partition. The existing updater and workflow are unchanged. The
literal bilingual contract is specified independently of the updater; all
64 combinations of correct/incorrect English role, Vietnamese role, English
heading, Vietnamese heading, uniqueness and permanent placement are checked
against the all-correct requirement. Exactly one is accepted (FP/FN = 0/0
in this finite domain); all 63 malformed cases are rejected. Four actual
synthetic statistics rewrites (two newline styles, two contribution counts)
retain the exact team section, validate the independent partition oracle and
are idempotent; eight injected row-removal negatives are detected. The prior
24 rewrite cases and all existing regressions also pass.

Run `python -m unittest discover -s tests -v` and
`python -O -m unittest discover -s tests -v`. Windows Python 3.12.0 and
WSL Linux Python 3.10.12: 18/18 tests in each mode, exit 0 (no skipped tests).
No live API, credentials, refresh, or hosted CI was run. This is exhaustive
only within the stated bounded documentation model, not a proof of arbitrary
translation wording, live GitHub Markdown rendering, or any employment
relationship. No application/UI behavior changed; browser screenshot evidence
is not applicable to this Markdown profile content update.

**Manga Translator project entry (L1 documentation-only).** Both locale
pages list the maintained [Manga Translator fork](https://github.com/altsun/manga-translator)
immediately after Manga Reader, with its OCR, translation, typesetting and
image-export scope. The public upstream relationship and default `fork-main`
were checked; the feature description is grounded in the [fork README at
b948b22](https://github.com/altsun/manga-translator/blob/b948b22c5d5fd342b97a221f821251e1ebe130db/README.md).
The pre-existing source-line fork count, generated statistics, AI team,
other profile text, updater, and workflows are not changed by this patch.

The literal bilingual membership oracle checks four presence states: one
accepted, three rejected, FP/FN 0/0. Eight additional synthetic corruptions
(wrong ownership wording, upstream instead of fork link, duplicate entry,
and misplaced entry for each locale) are rejected. The actual statistics
updater preserves the exact permanent entry and is idempotent in four
synthetic LF/CRLF and contribution-count rewrites; four injected removal
negatives fail the independent partition oracle. Prior regression controls
remain unchanged. Run:

```sh
python -B -m unittest discover -s tests -v
python -B -O -m unittest discover -s tests -v
```

Windows Python 3.12.0 and WSL Linux Python 3.10.12: 19/19 tests passed in
each mode (exit 0, no skips). This is a bounded literal documentation and
synthetic refresh check, not a proof of translations, live GitHub rendering,
feature operation, ownership of upstream code, or a real weekly refresh.
The public source metadata and README were read for factual attribution.
No application UI, hosted CI, dependency installation, live refresh or
network/provider access by the verifier took place.

## Public source lines

The weekly job counts non-blank physical lines (LF, CRLF or CR), including comments, on the
default-branch commits of seven explicitly selected, publicly owned projects:
Agent Ops, CV Studio, Manga Reader, Phi Calculator, Relationships, My-Lisps,
and Vietnamese Unicode Converter. It excludes forks, archived repositories,
mirrors, private work, dependency/build directories, known generated and
minified paths, and non-source extensions. This is a repository-size metric,
not a claim of personal authorship or an exhaustive inventory of all projects.
The only exception to the fork exclusion is the explicitly selected public
Manga Translator fork. Its entire eligible snapshot, including upstream code,
counts once in the total and is reported separately from the non-fork subtotal.
The language-bytes chart is unchanged and still excludes all forks.

Vendored or generated code with ordinary names outside the exclusion policy may
still be included. Keep the project allowlist and exclusion policy small.

Each public identity is checked first and codeload is anonymous, addressed by
the exact commit, and never followed on redirect. Source is parsed in memory
without extraction or execution; an invalid or incomplete count does not
replace the previous profile statistics. Data caps are not proofs about GitHub.

Run `python -m unittest discover -s tests -v`. The independent labelled-fixture
oracle checks all 64 combinations of file type, extension, generated path,
vendor path and line fixture, including BOM, mixed newlines, legacy single-byte text and comments. A
separate 32-state identity model accepts only the public, non-archived
altsun identity with the configured fork classification, and otherwise does
not load the archive. Nine independent output cases assert that the fork
subtotal is labelled and included once in the combined total. Injected duplicate/unsafe paths, wrong archive
root, NUL-containing data, missing source and each size boundary are negative
controls. This is exhaustive for those finite domains, not a proof of the
network, parser internals or project authorship.

To reuse the counter without changing any profile files, run from the repo root:

```sh
python scripts/profile_loc.py
python scripts/profile_loc.py --json
```

On Windows, `py -3 scripts/profile_loc.py` runs the same command. Both output
modes consume the same counts as the weekly updater; JSON additionally lists
which entries are forks in `forks`; the CLI fixture verifies
identical totals and rejects a call into the profile writer.

Initial measurement (2026-12-21 ICT): **90,884 lines** from these exact public snapshots. This receipt is historical; the profile count refreshes weekly.

| Project | Source commit | Non-blank lines |
| --- | --- | ---: |
| agent-ops | [2b6ccf0](https://github.com/altsun/agent-ops/commit/2b6ccf0faa1ec66ab13bdaaeab8acf8d9f2f8291) | 32,724 |
| cv-studio | [714fc27](https://github.com/altsun/cv-studio/commit/714fc2700304d682ecf0fd6271afc7241bf6eda6) | 7,532 |
| manga-reader | [490ed34](https://github.com/altsun/manga-reader/commit/490ed344047988b895f3b3640b856ef48dd813b2) | 9,492 |
| phi-calculator | [64af9c8](https://github.com/altsun/phi-calculator/commit/64af9c814c70eb2ebe587119eb14aaace295c260) | 3,580 |
| relationships | [3fb821a](https://github.com/altsun/relationships/commit/3fb821aa210974ba98b2be44f753375b7bec0cfa) | 7,467 |
| My-Lisps | [216aab7](https://github.com/altsun/My-Lisps/commit/216aab77d6b8e1cfdbdf61ea380add8caf7a718b) | 29,875 |
| Vietnamese-Unicode-Converter | [a8bd886](https://github.com/altsun/Vietnamese-Unicode-Converter/commit/a8bd88612f7e954d34001572835c79f4109b83d4) | 214 |

Manga Translator fork inclusion receipt (2026-12-21 ICT): the public
[`fork-main` snapshot `b96a83a`](https://github.com/altsun/manga-translator/commit/b96a83a8f7c39575cd1c12434562055005835c93)
has **39,991** non-blank source lines. The combined displayed receipt pairs it
with the seven snapshots above. This does not measure changes versus upstream
or lines individually authored by altsun.

**freeCodeCamp supporter badge (L1).** Reconstructed from the user's saved
freeCodeCamp profile HTML, not the screenshot. The original inline 560×560
SVG was isolated immediately before the `Supporter` / `Donated to the community`
description (original SVG SHA-256
`a63e7c067f32cc5e00020fffb09688e8fc5e7ee2abad64abe7023c38f32ec957`).
All 74 vector shapes are preserved, with only the CSS primary color resolved
to the navy palette and the exact source text composed into a self-contained
283×127 SVG card. The private saved HTML, other profile details, payment
information and donation amount are not published. Both localized Community
sections link to the donation page and the owner's freeCodeCamp profile.
The independent 16-state presence/link/claim oracle accepts only the all-correct
bilingual state; 15 malformed states are rejected. The passive SVG check
validates the complete 74-shape canonical geometry digest
`4175ed6181bff4d0fb7ce60521eb42963906f97d0521a0a430090f39c5c2512d`,
source labels and the absence of external/executable elements. Weekly stats
partition tests ensure the refresh cannot overwrite the badges. This verifies
the bounded documentation/asset contract, not a donation amount or GitHub's
renderer.

**Visitor counter (L1 documentation-only).** Both locale pages show one
[GitHub Profile Views Counter](https://github.com/antonkomarev/github-profile-views-counter)
badge from the existing free service: `username=altsun`, `color=0e75b6`, `style=flat`,
label `Profile views` in English and `Lượt xem hồ sơ` in Vietnamese. The badge sits
after the introduction (after the Projects/contributions navigation in English) and
before the AI team heading, outside the generated statistics partition. Both URLs
count the same `altsun` profile; the service increments only requests whose
User-Agent starts with `github-camo`, so GitHub's image proxy is the counter client.
It counts rendered page hits, including repeat views and automated fetches, not
unique people. When the external service is unavailable or changes its URL, the
badge may not render; the displayed count is owned by that service and is not
verifiable from this repository. The checked-in labels and URLs were also rendered
by the service at review time.

Run `python -B -m unittest discover -s tests -v` (and with `-O`). Windows Python
3.12.0 and WSL Linux Python 3.10.12: 20/20 tests passed in each mode, exit 0, no
skips. `test_visitor_counter_bilingual_contract` checks the exact URL, label, alt
text, placement and that each locale has one badge outside generated statistics.
Its independent 2×2×2 presence/placement truth table accepts the one intended state
and rejects the other seven; six additional negative controls cover a wrong
username, wrong labels, duplicate badges and a missing badge in each locale.
Synthetic weekly refreshes (LF/CRLF, 0/1000 PRs) keep both badges unchanged and
idempotent. This verifies the Markdown contract only, not the external service's
uptime, count, or GitHub's live rendering.
