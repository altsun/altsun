import importlib.util
import hashlib
import json
import itertools
import re
import struct
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("profile_stats", ROOT / "scripts/update_stats.py")
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)


class ProfileContract(unittest.TestCase):
    def test_bilingual_profile_navigation_and_badge(self):
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        vi = (ROOT / "README.vi.md").read_text(encoding="utf-8")
        badge = "assets/psf-donor.png"

        def verify_pair(english, vietnamese):
            self.assertIn("[Tiếng Việt](README.vi.md)", english)
            self.assertIn("[English](README.md)", vietnamese)
            self.assertEqual((english.count(stats.START), english.count(stats.END)), (1, 1))
            self.assertNotIn(stats.START, vietnamese)
            self.assertNotIn(stats.END, vietnamese)
            self.assertNotIn("## Tiếng Việt", english)
            self.assertIn("## Community", english)
            self.assertIn("## Cộng đồng", vietnamese)
            self.assertIn("I donated to the [Python Software Foundation]", english)
            self.assertIn("Mình đã quyên góp cho [Python Software Foundation]", vietnamese)
            for page in (english, vietnamese):
                self.assertNotIn("Supporting Member", page)
                self.assertNotIn("thành viên ủng hộ", page)
                self.assertNotIn("assets/psf-supporting-member.png", page)
                self.assertEqual(page.count(f'src="{badge}"'), 1)
                self.assertIn("https://www.python.org/psf/donations/", page)
                for project in ("agent-ops", "cv-studio", "manga-reader"):
                    self.assertIn(f"](https://github.com/altsun/{project})", page)

        verify_pair(en, vi)
        for better_link, marker_owner, badge_pair, locale_boundary in itertools.product((False, True), repeat=4):
            english = en if better_link else en.replace("(README.vi.md)", "(missing.md)", 1)
            if not locale_boundary:
                english += "\n## Tiếng Việt\n"
            vietnamese = vi if marker_owner else vi + "\n" + stats.START + "\n"
            if not badge_pair:
                vietnamese = vietnamese.replace(badge, "assets/missing.png", 1)
            if all((better_link, marker_owner, badge_pair, locale_boundary)):
                verify_pair(english, vietnamese)
            else:
                with self.assertRaises(AssertionError):
                    verify_pair(english, vietnamese)

        # Exhaust the 2×2 membership-claim states independently of the badge state.
        for en_claim, vi_claim in itertools.product((False, True), repeat=2):
            english = en + ("\nI'm a Supporting Member." if en_claim else "")
            vietnamese = vi + ("\nMình là thành viên ủng hộ." if vi_claim else "")
            if en_claim or vi_claim:
                with self.assertRaises(AssertionError):
                    verify_pair(english, vietnamese)
            else:
                verify_pair(english, vietnamese)

        data = (ROOT / badge).read_bytes()
        self.assertEqual(data[:16], b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        self.assertEqual(struct.unpack(">II", data[16:24]), (1080, 1080))

    def test_freecodecamp_supporter_badge(self):
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        vi = (ROOT / "README.vi.md").read_text(encoding="utf-8")
        badge = "assets/freecodecamp-supporter.svg"
        profile = "https://www.freecodecamp.org/altsun"
        claims = (
            "I also donated to [freeCodeCamp](https://www.freecodecamp.org/donate/).",
            "Mình cũng đã quyên góp cho [freeCodeCamp](https://www.freecodecamp.org/donate/).",
        )

        def verify_pair(english, vietnamese):
            for page, claim, heading in zip((english, vietnamese), claims, ("## Community", "## Cộng đồng")):
                self.assertEqual(page.count(claim), 1)
                self.assertEqual(page.count(f'src="{badge}"'), 1)
                self.assertRegex(page, rf'<a href="{re.escape(profile)}"><img src="{re.escape(badge)}" alt="freeCodeCamp Supporter [^"]+" width="260"></a>')
                self.assertGreater(page.index(claim), page.index(heading))
                self.assertNotIn("freeCodeCamp membership", page)
            self.assertLess(english.index(badge), english.index(stats.START))

        # Independent 16-state contract: both locale claims, correct asset, correct source link.
        for en_claim, vi_claim, asset, link in itertools.product((False, True), repeat=4):
            english = en if en_claim else en.replace(claims[0], "I am a freeCodeCamp member.")
            vietnamese = vi if vi_claim else vi.replace(claims[1], "Mình là thành viên freeCodeCamp.")
            if not asset:
                vietnamese = vietnamese.replace(badge, "assets/missing.png")
            if not link:
                english = english.replace(profile, "https://www.freecodecamp.org/")
            if all((en_claim, vi_claim, asset, link)):
                verify_pair(english, vietnamese)
            else:
                with self.assertRaises(AssertionError):
                    verify_pair(english, vietnamese)

        # Original vector geometry from the user-provided HTML, with only the
        # theme color resolved to the freeCodeCamp navy. No external reference.
        ns = "{http://www.w3.org/2000/svg}"
        root = ET.fromstring((ROOT / badge).read_text(encoding="utf-8"))
        self.assertEqual(root.tag, ns + "svg")
        self.assertEqual(root.get("viewBox"), "0 0 283 127")
        self.assertEqual(root.findtext(ns + "title"), "freeCodeCamp Supporter")
        self.assertEqual(root.findtext(ns + "desc"), "Donated to the community")
        self.assertEqual([n.text for n in root.iter(ns + "text")],
                         ["Supporter", "Donated to the", "community"])
        symbol = root.find(ns + "svg")
        self.assertEqual(symbol.get("viewBox"), "0 0 560 560")
        self.assertEqual(len(symbol), 74)
        self.assertTrue(all(n.tag in (ns + "path", ns + "circle") for n in symbol))
        shapes = [[n.tag.removeprefix(ns), sorted(n.attrib.items())] for n in symbol]
        geometry = hashlib.sha256(json.dumps(shapes, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        self.assertEqual(geometry, "4175ed6181bff4d0fb7ce60521eb42963906f97d0521a0a430090f39c5c2512d")
        for part in root.iter():
            self.assertIn(part.tag, {ns + t for t in ("svg", "title", "desc", "rect", "g", "text", "path", "circle")})
            for key, value in part.attrib.items():
                self.assertFalse("href" in key or key.lower().startswith("on") or key == "style")
                self.assertFalse("url(" in value or "http:" in value or "https:" in value or "var(" in value)


    def test_ai_team_bilingual_contract(self):
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        vi = (ROOT / "README.vi.md").read_text(encoding="utf-8")
        headings = ("## AI team", "## Đội ngũ AI")
        projects = ("## Projects", "## Dự án nổi bật")
        descriptions = (
            "AI collaborators supporting my projects (not human employees):",
            "Các cộng sự AI hỗ trợ dự án của mình (không phải nhân viên con người):",
        )
        rows = (
            (
                "- **Mana (ChatGPT Dot)** — project coordination, review and verification, and releases.",
                "- **Clare (OpenClaw)** — local development, automation, and integration support.",
            ),
            (
                "- **Mana (ChatGPT Dot)** — điều phối dự án, review và kiểm chứng, phát hành.",
                "- **Clare (OpenClaw)** — hỗ trợ phát triển cục bộ, tự động hóa và tích hợp.",
            ),
        )

        def verify_pair(english, vietnamese):
            for page, heading, project, description, expected in zip(
                (english, vietnamese), headings, projects, descriptions, rows
            ):
                self.assertEqual(page.count(heading), 1)
                self.assertEqual(page.count(project), 1)
                section = page.split(heading, 1)[1].split("\n## ", 1)[0]
                self.assertLess(page.index(heading), page.index(project))
                self.assertEqual(section.strip().splitlines(),
                                 [description, "", *expected])
                for name in ("Mana", "Clare"):
                    self.assertEqual(len(re.findall(rf"\b{name}\b", page)), 1)
            self.assertLess(english.index(headings[0]), english.index(stats.START))
            self.assertNotIn(stats.START, vietnamese)
            self.assertNotIn(stats.END, vietnamese)

        verify_pair(en, vi)
        # The expected correct state is separately specified: both roles,
        # both AI-team headings, unique agent names and permanent ownership.
        section = en[en.index(headings[0]):en.index(projects[0])]
        fp = fn = admitted = 0
        for state in itertools.product((False, True), repeat=6):
            en_role, vi_role, en_heading, vi_heading, unique, permanent = state
            english, vietnamese = en, vi
            if not permanent:
                english = english.replace(section, "", 1).replace(
                    stats.START, stats.START + "\n" + section, 1)
            if not en_role:
                english = english.replace(rows[0][0], "- **Mana (ChatGPT Dot)** — human employee.", 1)
            if not vi_role:
                vietnamese = vietnamese.replace(rows[1][1], "- **Clare (OpenClaw)** — nhân viên.", 1)
            if not en_heading:
                english = english.replace(headings[0], "## Team", 1)
            if not vi_heading:
                vietnamese = vietnamese.replace(headings[1], "## Team", 1)
            if not unique:
                english += "\nMana\n"
            try:
                verify_pair(english, vietnamese)
                actual = True
            except AssertionError:
                actual = False
            expected = all(state)
            admitted += actual
            fp += actual and not expected
            fn += expected and not actual
        self.assertEqual((admitted, fp, fn), (1, 0, 0))

        # Exercise the actual updater with synthetic new statistics, not a real API.
        for eol, count in itertools.product(("\n", "\r\n"), (0, 1000)):
            source = en.replace("\n", eol)
            updated = stats.replace_stats(source, stats.render({"Python": 5}, count))
            self.assert_partition(source, updated)
            self.assertNotEqual(source, updated)
            self.assertIn(section.replace("\n", eol), updated)
            verify_pair(updated.replace("\r\n", "\n"), vi)
            self.assertEqual(stats.replace_stats(updated, stats.render({"Python": 5}, count)), updated)
            for row in rows[0]:
                corrupted = updated.replace(row, "", 1)
                self.assertNotEqual(corrupted, updated)
                with self.assertRaises(AssertionError):
                    self.assert_partition(source, corrupted)

    def test_repository_traffic_block_is_bilingual_and_permanent(self):
        en = (ROOT / "README.md").read_text(encoding="utf-8")
        vi = (ROOT / "README.vi.md").read_text(encoding="utf-8")
        start, end = "<!-- TRAFFIC:START -->", "<!-- TRAFFIC:END -->"
        headings = ("## AI team", "## Đội ngũ AI")
        intros = (
            "[Open-source contributions](https://github.com/freeCodeCamp/freeCodeCamp/pulls?q=is%3Apr+is%3Amerged+author%3Aaltsun)",
            "các dự án mã nguồn mở của mình còn dùng Python, TypeScript và AutoLISP.",
        )
        locale_dirs = ("assets/traffic/en/", "assets/traffic/vi/")
        dataset = json.loads((ROOT / "data" / "github-traffic.json").read_text(encoding="utf-8"))
        expected_metrics = []
        if dataset.get("window") is not None:
            expected_metrics += ["repo-views-14d.svg", "unique-visitors-14d.svg"]
        if dataset["totals"]["complete"] and dataset["totals"]["observed_days"] > 0:
            expected_metrics.append("repo-views-since-tracking.svg")
        all_metrics = (
            "repo-views-14d.svg",
            "unique-visitors-14d.svg",
            "repo-views-since-tracking.svg",
        )

        def verify_pair(english, vietnamese):
            for page, heading, intro, directory in zip(
                (english, vietnamese), headings, intros, locale_dirs
            ):
                self.assertEqual(page.count(start), 1)
                self.assertEqual(page.count(end), 1)
                block = page.split(start, 1)[1].split(end, 1)[0]
                self.assertLess(page.index(intro), page.index(start))
                self.assertLess(page.index(start), page.index(heading))
                permanent = page.replace(start + block + end, "")
                self.assertNotIn(start, permanent)
                self.assertNotIn(end, permanent)
                for forbidden in ("komarev.com", "ghpvc", "Profile views", "Lượt xem hồ sơ"):
                    self.assertNotIn(forbidden, page)
                for metric in all_metrics:
                    self.assertEqual(
                        block.count(directory + metric),
                        1 if metric in expected_metrics else 0,
                    )
                self.assertIn("GitHub REST Traffic API", block)
                self.assertIn("method and limits" if heading == headings[0] else "phương pháp và giới hạn", block)

        verify_pair(en, vi)

        # Independent 2x2x2 contract: both locale blocks are present and live
        # outside the generated statistics partition.
        traffic_block = en[en.index(start):en.index(end) + len(end)]
        results = []
        for en_ok, vi_ok, permanent in itertools.product((False, True), repeat=3):
            english = en if en_ok else en.split(start, 1)[0] + en.split(end, 1)[1]
            vietnamese = vi if vi_ok else vi.split(start, 1)[0] + vi.split(end, 1)[1]
            if not permanent:
                english = en + traffic_block
            try:
                verify_pair(english, vietnamese)
                accepted = True
            except (AssertionError, ValueError):
                accepted = False
            results.append((en_ok, vi_ok, permanent, accepted))
        self.assertEqual([state for state in results if state[3]],
                         [(True, True, True, True)])

        # Missing, duplicated and misplaced blocks are negative controls.
        for english, vietnamese in (
            (en.split(start, 1)[0] + en.split(end, 1)[1], vi),
            (en, vi.split(start, 1)[0] + vi.split(end, 1)[1]),
            (en + traffic_block, vi),
        ):
            self.assertNotEqual((english, vietnamese), (en, vi))
            with self.assertRaises(AssertionError):
                verify_pair(english, vietnamese)
        moved = en.replace(traffic_block, "").replace(
            stats.START, stats.START + "\n" + traffic_block
        )
        with self.assertRaises(AssertionError):
            verify_pair(moved, vi)

        # The existing weekly statistics updater preserves the traffic block.
        for eol, count in itertools.product(("\n", "\r\n"), (0, 1000)):
            source = en.replace("\n", eol)
            updated = stats.replace_stats(source, stats.render({"Python": 5}, count))
            self.assert_partition(source, updated)
            self.assertNotEqual(source, updated)
            verify_pair(updated.replace("\r\n", "\n"), vi)
            self.assertEqual(stats.replace_stats(updated, stats.render({"Python": 5}, count)), updated)
            before_block = source.split(start, 1)[1].split(end, 1)[0]
            after_block = updated.split(start, 1)[1].split(end, 1)[0]
            self.assertEqual(before_block, after_block)

    def test_manga_translator_bilingual_project(self):
        en, vi = ((ROOT / name).read_text(encoding="utf-8")
                  for name in ("README.md", "README.vi.md"))
        link = "https://github.com/altsun/manga-translator"
        headings = ("## Projects", "## Dự án nổi bật")
        titles = (
            f"### [Manga Translator]({link}) · Browser-based manga translation",
            f"### [Manga Translator]({link}) · Dịch truyện tranh trên trình duyệt",
        )
        descriptions = (
            "A maintained fork for recognizing text in manga images (OCR), translating it, and typesetting the translation before exporting images.",
            "Một bản fork được duy trì để nhận dạng chữ (OCR) trong ảnh truyện tranh, dịch và dàn chữ bản dịch trước khi xuất ảnh.",
        )
        endings = ("**Where it started:**", "**Những dự án đầu tiên:**")
        blocks = (titles[0] + "\n" + descriptions[0] + "\n\n",
                  titles[1] + "\n\n" + descriptions[1] + "\n\n")

        def verify(english, vietnamese):
            for page, heading, title, description, ending, block in zip(
                (english, vietnamese), headings, titles, descriptions, endings, blocks
            ):
                # Generated stats may already link to this fork; count only
                # permanent text and require its unique project entry.
                permanent = page.split(stats.START, 1)[0] + (
                    page.split(stats.END, 1)[1] if stats.END in page else ""
                )
                self.assertEqual(permanent.count(f"]({link})"), 1)
                projects = permanent.split(heading, 1)[1].split(ending, 1)[0]
                project_headings = re.findall(r"^### .+$", projects, re.M)
                readers = [line for line in project_headings
                           if "](https://github.com/altsun/manga-reader)" in line]
                self.assertEqual(len(readers), 1)
                previous = project_headings.index(readers[0])
                self.assertEqual(project_headings[previous + 1:previous + 2], [title])
                self.assertIn(block, projects)
                self.assertEqual(permanent.count(description), 1)

        # Independent truth table: both locale entries must be present.
        admitted = fp = fn = 0
        for en_present, vi_present in itertools.product((False, True), repeat=2):
            try:
                verify(en if en_present else en.replace(blocks[0], ""),
                       vi if vi_present else vi.replace(blocks[1], ""))
                actual = True
            except (AssertionError, IndexError, ValueError):
                actual = False
            expected = en_present and vi_present
            admitted += actual
            fp += actual and not expected
            fn += expected and not actual
        self.assertEqual((admitted, fp, fn), (1, 0, 0))

        # Literal ownership, link, uniqueness and placement controls in both locales.
        for i in range(2):
            page = (en, vi)[i]
            for bad in (
                page.replace(descriptions[i], "Original project by me.", 1),
                page.replace(titles[i], titles[i].replace(link, "https://github.com/vukidrock/manga-translator"), 1),
                page + blocks[i],
                page.replace(blocks[i], "", 1) + blocks[i],
            ):
                self.assertNotEqual(page, bad)
                with self.assertRaises((AssertionError, IndexError, ValueError)):
                    verify(bad, vi) if i == 0 else verify(en, bad)

        # Actual synthetic refresh keeps the permanent project entry unchanged.
        for eol, count in itertools.product(("\n", "\r\n"), (0, 1000)):
            source = en.replace("\n", eol)
            updated = stats.replace_stats(source, stats.render({"Python": 5}, count))
            self.assert_partition(source, updated)
            self.assertNotEqual(source, updated)
            verify(updated.replace("\r\n", "\n"), vi)
            self.assertEqual(stats.replace_stats(updated, stats.render({"Python": 5}, count)), updated)
            removed = updated.replace(blocks[0].replace("\n", eol), "", 1)
            self.assertNotEqual(removed, updated)
            with self.assertRaises(AssertionError):
                self.assert_partition(source, removed)

    def assert_partition(self, original, result):
        # Independent regex-based oracle for the updater's split-based rewrite.
        pattern = re.compile(
            r"\A(.*?)" + re.escape(stats.START) + r".*?" + re.escape(stats.END) + r"(.*)\Z",
            re.S,
        )
        expected, actual = pattern.fullmatch(original), pattern.fullmatch(result)
        self.assertIsNotNone(expected)
        self.assertIsNotNone(actual)
        self.assertEqual(result.count(stats.START), 1)
        self.assertEqual(result.count(stats.END), 1)
        self.assertEqual(actual.groups(), expected.groups())

    def test_generated_stats_are_confined_to_their_partition(self):
        profile = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("![Build. Automate. Verify.](assets/profile-banner.svg)", profile)
        inputs = ({}, {"Python": 5}, {"TypeScript": 2, "C<&": 3}, {"AutoLISP": 0})
        separators = ("\n", "\r\n")
        count = 0
        for eol, languages, merged in itertools.product(separators, inputs, (0, 15, 1000)):
            with self.subTest(eol=eol, languages=languages, merged=merged):
                source = profile.replace("\n", eol)
                updated = stats.replace_stats(source, stats.render(languages, merged))
                self.assert_partition(source, updated)
                self.assertEqual(stats.replace_stats(updated, stats.render(languages, merged)), updated)
                count += 1
        self.assertEqual(count, 24)

    def test_partition_oracle_rejects_overwrites(self):
        profile = (ROOT / "README.md").read_text(encoding="utf-8")
        updated = stats.replace_stats(profile, stats.render({"Python": 5}, 15))
        wrong = [
            updated.replace("assets/profile-banner.svg", "assets/languages.svg", 1),
            updated.replace("[Browse all repositories", "[Browse old repositories", 1),
            updated.replace(stats.START, stats.START + stats.START, 1),
        ]
        for mutation in wrong:
            self.assertNotEqual(updated, mutation)
            with self.assertRaises(AssertionError):
                self.assert_partition(profile, mutation)

    def test_banner_is_passive_and_self_contained(self):
        svg = "{http://www.w3.org/2000/svg}"
        markup = (ROOT / "assets/profile-banner.svg").read_text(encoding="utf-8")
        root = ET.fromstring(markup)
        allowed = {
            "svg", "title", "desc", "defs", "linearGradient", "stop", "pattern", "circle",
            "rect", "path", "text", "g",
        }
        ids = {item.attrib["id"] for item in root.iter() if "id" in item.attrib}
        self.assertEqual(root.tag, svg + "svg")
        self.assertEqual(root.attrib["role"], "img")
        self.assertEqual(root.attrib["viewBox"], "0 0 920 228")
        self.assertTrue(set(root.attrib["aria-labelledby"].split()) <= ids)
        for part in root.iter():
            self.assertTrue(part.tag.startswith(svg) and part.tag[len(svg):] in allowed)
            for attr, value in part.attrib.items():
                self.assertFalse("href" in attr.lower() or attr.lower().startswith("on"))
                self.assertFalse(attr.lower() == "style")
                if "url(" in value:
                    ref = re.fullmatch(r"url\(#([A-Za-z0-9-]+)\)", value)
                    self.assertIsNotNone(ref)
                    self.assertIn(ref.group(1), ids)
