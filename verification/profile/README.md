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
