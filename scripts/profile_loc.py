"""Count non-blank tracked source lines in selected public projects."""

import gzip
import io
import re
import tarfile
from pathlib import PurePosixPath
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

OWNER = "altsun"
PROJECTS = (
    "agent-ops", "cv-studio", "manga-reader", "phi-calculator", "relationships",
    "My-Lisps", "Vietnamese-Unicode-Converter",
)
# No automatic fork discovery. Identity must match the configured fork status.
FORKS = ("manga-translator",)
SOURCE = frozenset(".c .h .cpp .hpp .cs .css .go .html .java .js .jsx .lean .lsp .mjs .cjs "
                   ".ps1 .py .rb .rs .sh .sql .ts .tsx .vue .svelte".split())
EXCLUDED = frozenset(
    ".git .github .venv .next coverage dist build out vendor node_modules "
    "__pycache__ generated snapshots __snapshots__ third_party".split()
)
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_UNPACKED = 96 * 1024 * 1024
MAX_SOURCE_FILE = 2 * 1024 * 1024
MAX_ENTRIES = 25_000


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LimitedStream:
    """Reject archives whose actual decompressed byte stream exceeds the budget."""

    def __init__(self, source):
        self.source = source
        self.remaining = MAX_UNPACKED

    def read(self, size=-1):
        if size < 0:
            raise ValueError("Archive reader must use bounded reads")
        data = self.source.read(min(size, self.remaining + 1))
        self.remaining -= len(data)
        if self.remaining < 0:
            raise ValueError("Archive exceeds decompressed size limit")
        return data


def download(project, sha):
    # Codeload receives no GitHub token; if a repository is no longer public
    # the anonymous request must fail rather than fetch private contents.
    url = f"https://codeload.github.com/{OWNER}/{project}/tar.gz/{sha}"
    with build_opener(NoRedirects()).open(
        Request(url, headers={"User-Agent": "altsun-profile"}), timeout=30
    ) as response:
        data = response.read(MAX_ARCHIVE + 1)
    if len(data) > MAX_ARCHIVE:
        raise ValueError("Archive exceeds compressed size limit")
    return data


def eligible(path):
    lower = path.name.lower()
    return (path.suffix.lower() in SOURCE
            and not any(part.lower() in EXCLUDED for part in path.parts[:-1])
            and not any(marker in lower for marker in (".min.", ".generated.", ".gen."))
            and not lower.endswith(".d.ts"))


def count_archive(data, root):
    if len(data) > MAX_ARCHIVE:
        raise ValueError("Archive exceeds compressed size limit")
    paths = set()
    lines = 0
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as decompressed:
        stream = LimitedStream(decompressed)
        with tarfile.open(fileobj=stream, mode="r|", bufsize=8192) as archive:
            for member in archive:
                parts = member.name.split("/")
                if (parts[0] != root or any(part in ("", ".", "..") for part in parts)
                        or member.name in paths or len(paths) >= MAX_ENTRIES):
                    raise ValueError("Unexpected or duplicated archive path")
                paths.add(member.name)
                if not member.isfile() or len(parts) == 1:
                    continue
                path = PurePosixPath(*parts[1:])
                if not eligible(path):
                    continue
                if not 0 <= member.size <= MAX_SOURCE_FILE:
                    raise ValueError("Source file exceeds size limit")
                data = archive.extractfile(member).read(MAX_SOURCE_FILE + 1)
                if len(data) != member.size or b"\0" in data:
                    raise ValueError("Invalid source file")
                # Line endings and ASCII blank space are encoding-independent for
                # the UTF-8 and legacy single-byte source files in this set.
                lines += sum(bool(line.strip()) for line in
                             re.split(rb"\r\n|\n|\r", data.removeprefix(b"\xef\xbb\xbf")))
        # Verify gzip integrity and enforce the decompressed cap even after tar EOF.
        while stream.read(8192):
            pass
    if not lines:
        raise ValueError("No eligible source lines in selected project")
    return lines


def collect(fetch, load=download):
    result = {}
    for project in (*PROJECTS, *FORKS):
        meta = fetch(f"repos/{OWNER}/{project}")
        if (meta.get("full_name") != f"{OWNER}/{project}"
                or meta.get("private") is not False or meta.get("fork") is not (project in FORKS)
                or meta.get("archived") is not False):
            raise ValueError(f"Selected project is no longer an eligible public repository: {project}")
        ref = meta["default_branch"]
        commit = fetch(f"repos/{OWNER}/{project}/commits/{quote(ref, safe='')}")
        sha = commit.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("GitHub did not resolve an exact source commit")
        result[project] = count_archive(load(project, sha), f"{project}-{sha}")
    return result


def main(argv=None, collect_counts=collect):
    """Print a fresh read-only count snapshot."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print machine-readable counts")
    options = parser.parse_args(argv)
    from update_stats import api

    counts = collect_counts(api)
    total = sum(counts.values())
    forks = {name: counts[name] for name in FORKS if name in counts}
    if options.json:
        print(json.dumps({"projects": counts, "forks": forks, "total": total}, sort_keys=True))
    else:
        for project, count in counts.items():
            label = " (public fork)" if project in forks else ""
            print(f"{project}{label}: {count:,}")
        print(f"Total: {total:,} non-blank source lines across {len(counts)} projects.")


if __name__ == "__main__":
    main()
