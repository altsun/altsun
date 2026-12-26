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
