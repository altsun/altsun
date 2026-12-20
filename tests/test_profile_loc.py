import io
import json
import itertools
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import profile_loc
import update_stats

ROOT = "project-" + "a" * 40


def tar_fixture(files, root=ROOT):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for path, data, regular in files:
            entry = tarfile.TarInfo(f"{root}/{path}")
            if regular:
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
            else:
                entry.type = tarfile.SYMTYPE
                entry.linkname = "known.py"
                archive.addfile(entry)
    return output.getvalue()


class LineCountContract(unittest.TestCase):
    def test_bounded_selection_and_nonblank_line_count(self):
        # The independent oracle is a product of fixture labels and enumerated
        # line counts, not the implementation's path or line parser.
        text_cases = [(b"", 0), (b"\xef\xbb\xbf\r\n ", 0),
                      (b"# comment\r\ncall()\n \t\nlast", 3),
                      (b" \rvalue \xa9\r\t", 1)]
        for regular, extension, generated, vendored, (raw, n) in itertools.product(
            (False, True), (False, True), (False, True), (False, True), text_cases
        ):
            positive = int(regular and extension and not generated and not vendored)
            name = "feature" + (".gen" if generated else "") + (".PY" if extension else ".png")
            path = ("package/vendor/" if vendored else "package/") + name
            data = tar_fixture([("known.py", b"x\n", True), (path, raw, regular)])
            self.assertEqual(profile_loc.count_archive(data, ROOT), 1 + positive * n)

    def test_readme_renders_aggregate_only_inside_existing_markers(self):
        old = f"before\n{update_stats.START}\nold\n{update_stats.END}\nafter\n"
        body = update_stats.render({"Python": 1}, 2, {"alpha": 1000, "beta": 234})
        result = update_stats.replace_stats(old, body)
        self.assertIn("**1,234 non-blank source lines** across **2 projects**", result)
        self.assertNotIn("alpha", result)
        self.assertEqual(result.split(update_stats.START)[0], "before\n")
        self.assertEqual(result.split(update_stats.END)[1], "\nafter\n")
        self.assertEqual(update_stats.replace_stats(result, body), result)

    def test_fork_is_labelled_without_double_counting(self):
        for owned, fork in itertools.product((1, 99, 1000), repeat=2):
            sources = {"sample": owned, "manga-translator": fork}
            body = update_stats.render_source_lines(sources)
            claims = [line for line in body.splitlines() if "**" in line]
            self.assertEqual(claims, [
                f"**{owned + fork:,} non-blank source lines** across **2 projects**.",
                f"- Selected non-fork repositories: **{owned:,}** lines.",
                "- [manga-translator](https://github.com/altsun/manga-translator) "
                f"(public fork): **{fork:,}** lines, including upstream code.",
            ])

    def test_archive_negative_controls(self):
        cases = [
            (tar_fixture([("../outside.py", b"x", True)]), "path"),
            (tar_fixture([("dup.py", b"x", True), ("dup.py", b"y", True)]), "path"),
            (tar_fixture([("wrong.py", b"x", True)], "other"), "path"),
            (tar_fixture([("binary.py", b"x\0", True)]), "Invalid"),
            (tar_fixture([("only.png", b"x", True)]), "No eligible"),
        ]
        for data, message in cases:
            with self.assertRaisesRegex(ValueError, message):
                profile_loc.count_archive(data, ROOT)
        with patch.object(profile_loc, "MAX_UNPACKED", 512):
            with self.assertRaisesRegex(ValueError, "decompressed"):
                profile_loc.count_archive(tar_fixture([("many.py", b"x" * 1024, True)]), ROOT)
        with patch.object(profile_loc, "MAX_SOURCE_FILE", 1):
            with self.assertRaisesRegex(ValueError, "Source file"):
                profile_loc.count_archive(tar_fixture([("many.py", b"xx", True)]), ROOT)
        with patch.object(profile_loc, "MAX_ARCHIVE", 1):
            with self.assertRaisesRegex(ValueError, "compressed"):
                profile_loc.count_archive(tar_fixture([("many.py", b"x", True)]), ROOT)

    def test_failed_source_refresh_preserves_both_existing_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            readme = Path(tmp, "README.md")
            chart = Path(tmp, "languages.svg")
            readme.write_bytes(b"existing profile")
            chart.write_bytes(b"existing chart")
            with patch.multiple(update_stats, README=readme, CHART=chart), \
                    patch.object(update_stats, "collect", return_value=({"Python": 1}, 2)), \
                    patch.object(profile_loc, "collect", side_effect=ValueError("bad source data")):
                with self.assertRaisesRegex(ValueError, "bad source data"):
                    update_stats.main()
            self.assertEqual(readme.read_bytes(), b"existing profile")
            self.assertEqual(chart.read_bytes(), b"existing chart")

    def test_cli_is_read_only_and_formats_the_same_total(self):
        for args in ([], ["--json"]):
            output = io.StringIO()
            snapshot = {"alpha": 1000, "manga-translator": 234}
            with redirect_stdout(output), patch.object(
                update_stats, "main", side_effect=AssertionError("profile rewrite")
            ):
                profile_loc.main(args, collect_counts=lambda unused: snapshot)
            if args:
                self.assertEqual(json.loads(output.getvalue()), {"projects": snapshot, "forks": {"manga-translator": 234}, "total": 1234})
            else:
                self.assertEqual(output.getvalue().splitlines(),
                                 ["alpha: 1,000", "manga-translator (public fork): 234",
                                  "Total: 1,234 non-blank source lines across 2 projects."])

    def test_bounded_public_identity_gate(self):
        accepted = {(False, True, True, False, False), (True, True, True, True, False)}
        for expected_fork, own, public, fork, archived in itertools.product((False, True), repeat=5):
            archive_calls = []
            def fetch(path):
                if "/commits/" in path:
                    self.assertEqual(path, "repos/altsun/project/commits/feature%2Fone")
                    return {"sha": "a" * 40}
                return {"full_name": "altsun/project" if own else "other/project",
                        "private": not public, "fork": fork, "archived": archived,
                        "default_branch": "feature/one"}
            def load(project, sha):
                archive_calls.append((project, sha))
                return tar_fixture([("main.py", b"x", True)])
            # The truth table accepts exactly one pattern for each allowlist category.
            with patch.multiple(profile_loc, PROJECTS=() if expected_fork else ("project",),
                                FORKS=("project",) if expected_fork else ()):
                if (expected_fork, own, public, fork, archived) in accepted:
                    self.assertEqual(profile_loc.collect(fetch, load), {"project": 1})
                    self.assertEqual(archive_calls, [("project", "a" * 40)])
                else:
                    with self.assertRaises(ValueError):
                        profile_loc.collect(fetch, load)
                    self.assertEqual(archive_calls, [])


if __name__ == "__main__":
    unittest.main()
