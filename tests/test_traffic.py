import copy
import datetime as dt
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "verification" / "traffic"))
import oracle  # noqa: E402
import update_traffic as traffic  # noqa: E402

check_spec = importlib.util.spec_from_file_location(
    "traffic_check", ROOT / "verification" / "traffic" / "check.py"
)
traffic_check = importlib.util.module_from_spec(check_spec)
check_spec.loader.exec_module(traffic_check)

UTC = dt.timezone.utc
NS = "{http://www.w3.org/2000/svg}"


def utc(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def make_payload(days, counts, uniques, top_uniques=None):
    views = [
        {
            "timestamp": f"{day}T00:00:00Z",
            "count": count,
            "uniques": unique,
        }
        for day, count, unique in zip(days, counts, uniques)
    ]
    top_count = sum(counts)
    if top_uniques is None:
        top_uniques = sum(uniques)
    return {"count": top_count, "uniques": top_uniques, "views": views}


def consecutive(start: str, n: int):
    first = dt.date.fromisoformat(start)
    return [(first + dt.timedelta(days=index)).isoformat() for index in range(n)]


def full_window(start: str, counts=None, uniques=None, top_uniques=None):
    days = consecutive(start, 14)
    counts = counts if counts is not None else [index % 3 for index in range(14)]
    uniques = uniques if uniques is not None else [min(count, 1) for count in counts]
    return make_payload(days, counts, uniques, top_uniques=top_uniques)


def snapshot_event(payload, observed_at):
    return {
        "kind": "snapshot",
        "payload": copy.deepcopy(payload),
        "observed_at": observed_at,
    }


def write_readme(path: Path, locale: str, eol: str = "\n", extra: str = "") -> None:
    if locale == "en":
        text = (
            f"# Profile{eol}{eol}Intro{eol}{eol}{traffic.START}{eol}old{eol}{traffic.END}"
            f"{eol}{eol}## AI team{eol}{eol}body{eol}{extra}"
        )
    else:
        text = (
            f"# Hồ sơ{eol}{eol}Giới thiệu{eol}{eol}{traffic.START}{eol}cũ{eol}{traffic.END}"
            f"{eol}{eol}## Đội ngũ AI{eol}{eol}nội dung{eol}{extra}"
        )
    path.write_bytes(text.encode("utf-8"))


def make_root(folder, eol: str = "\n") -> Path:
    root = Path(folder)
    (root / "data").mkdir(parents=True, exist_ok=True)
    write_readme(root / "README.md", "en", eol=eol)
    write_readme(root / "README.vi.md", "vi", eol=eol)
    return root


def collect(root: Path, payload, observed="2027-01-02T00:05:00Z", token="test-token"):
    now = utc(observed)
    return traffic.collect_and_update(
        root,
        token=token,
        now=now,
        fetcher=lambda url, supplied, at: copy.deepcopy(payload),
    )


def apply(dataset, payload, observed):
    snapshot = traffic.validate_snapshot(payload, utc(observed))
    return traffic.apply_snapshot(dataset, snapshot, observed)


def badge_bytes(locale: str, key: str, value: int) -> bytes:
    return traffic.render_badge(locale, key, value)


def parse_badge(data: bytes):
    root = ET.fromstring(data)
    texts = [node.text for node in root.iter(NS + "text")]
    title = root.findtext(NS + "title")
    desc = root.findtext(NS + "desc")
    return {"texts": texts, "title": title, "desc": desc, "root": root}


class SnapshotAndAggregationTests(unittest.TestCase):
    def test_oracle_matches_overlapping_upsert_once(self):
        first = make_payload(
            ["2027-01-01", "2027-01-02", "2027-01-03"], [5, 2, 0], [2, 1, 0], top_uniques=2
        )
        second = make_payload(
            ["2027-01-02", "2027-01-03", "2027-01-04"], [7, 0, 4], [1, 0, 2], top_uniques=2
        )
        events = [
            snapshot_event(first, "2027-01-03T00:05:00Z"),
            snapshot_event(second, "2027-01-04T00:05:00Z"),
        ]
        dataset = None
        for event in events:
            dataset = apply(dataset, event["payload"], event["observed_at"])
        expected = oracle.expected_final_state(events)
        self.assertEqual(
            {day: (entry["views"], entry["unique_visitors"]) for day, entry in dataset["daily"].items()},
            {day: (entry["views"], entry["unique_visitors"]) for day, entry in expected["daily"].items()},
        )
        self.assertEqual(dataset["daily"]["2027-01-02"]["views"], 7)
        self.assertEqual(dataset["daily"]["2027-01-03"]["views"], 0)
        self.assertEqual(dataset["totals"]["views_since_tracking"], 16)
        self.assertEqual(dataset["totals"]["observed_days"], 4)
        self.assertEqual(dataset["totals"]["complete"], True)

    def test_duplicate_records_are_rejected(self):
        payload = make_payload(["2027-01-01", "2027-01-01"], [2, 3], [1, 1])
        with self.assertRaises(traffic.ValidationError) as caught:
            traffic.validate_snapshot(payload, utc("2027-01-02T00:00:00Z"))
        self.assertEqual(caught.exception.code, "malformed_response:duplicate_day")

    def test_snapshot_replay_and_same_data_are_idempotent(self):
        payload = full_window("2026-12-19")
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            first = collect(root, payload, "2027-01-02T00:05:00Z")
            before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            replay = collect(root, payload, "2027-01-02T00:05:00Z")
            newer_same = collect(root, payload, "2027-01-02T06:05:00Z")
            self.assertEqual(replay["changed"], [])
            self.assertEqual(newer_same["changed"], [])
            after = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            self.assertEqual(before, after)
            dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(dataset, first["dataset"])

    def test_utc_day_boundaries_and_rejected_non_midnight(self):
        payload = {
            "count": 1,
            "uniques": 1,
            "views": [
                {"timestamp": "2027-01-01T00:00:00Z", "count": 1, "uniques": 1},
            ],
        }
        snapshot = traffic.validate_snapshot(payload, utc("2027-01-02T00:30:00Z"))
        self.assertEqual(snapshot["views"][0]["timestamp"], "2027-01-01T00:00:00Z")
        self.assertEqual(snapshot["start"], "2027-01-01")
        dataset = traffic.apply_snapshot(None, snapshot, "2027-01-02T00:30:00Z")
        self.assertEqual(list(dataset["daily"]), ["2027-01-01"])
        for timestamp in ("2027-01-01T23:00:00Z", "2027-01-01T00:00:00+07:00", "2027-01-01"):
            bad = {
                "count": 1,
                "uniques": 1,
                "views": [{"timestamp": timestamp, "count": 1, "uniques": 1}],
            }
            with self.assertRaises(traffic.ValidationError):
                traffic.validate_snapshot(bad, utc("2027-01-03T00:00:00Z"))
        future = {
            "count": 1,
            "uniques": 1,
            "views": [{"timestamp": "2027-01-03T00:00:00Z", "count": 1, "uniques": 1}],
        }
        with self.assertRaises(traffic.ValidationError):
            traffic.validate_snapshot(future, utc("2027-01-02T23:59:59Z"))

    def test_14_day_rolling_window_replaces_overlap(self):
        counts_a = [1] * 14
        uniques_a = [1] * 14
        first = full_window("2026-12-19", counts_a, uniques_a, top_uniques=4)
        counts_b = [2] + [0] * 12 + [5]
        uniques_b = [1] + [0] * 12 + [3]
        second = full_window("2026-12-20", counts_b, uniques_b, top_uniques=5)
        dataset = apply(None, first, "2027-01-02T00:05:00Z")
        dataset = apply(dataset, second, "2027-01-03T00:05:00Z")
        self.assertEqual(dataset["window"]["start"], "2026-12-20")
        self.assertEqual(dataset["window"]["end"], "2027-01-02")
        self.assertEqual(dataset["window"]["views"], 7)
        self.assertEqual(dataset["window"]["unique_visitors"], 5)
        # The oldest day is retained once in history; overlap days are replaced, not added.
        self.assertEqual(dataset["daily"]["2026-12-19"]["views"], 1)
        self.assertEqual(dataset["daily"]["2026-12-20"]["views"], 2)
        self.assertEqual(dataset["totals"]["observed_days"], 15)
        self.assertEqual(dataset["totals"]["views_since_tracking"], 1 + 2 + 5)
        self.assertEqual(dataset["totals"]["missing_days"], 0)

    def test_out_of_order_observation_does_not_overwrite_newer(self):
        newer = make_payload(["2027-01-02", "2027-01-03"], [9, 4], [3, 2], top_uniques=4)
        older = make_payload(["2027-01-01", "2027-01-02"], [5, 3], [2, 1], top_uniques=2)
        events = [
            snapshot_event(newer, "2027-01-04T00:05:00Z"),
            snapshot_event(older, "2027-01-03T00:05:00Z"),
        ]
        dataset = apply(apply(None, newer, "2027-01-04T00:05:00Z"), older, "2027-01-03T00:05:00Z")
        expected = oracle.expected_final_state(events)
        self.assertEqual(dataset["daily"]["2027-01-02"]["views"], 9)
        self.assertEqual(dataset["window"]["views"], 13)
        self.assertEqual(dataset["window"]["observed_at"], "2027-01-04T00:05:00Z")
        self.assertEqual(
            {day: (entry["views"], entry["unique_visitors"]) for day, entry in dataset["daily"].items()},
            {day: (entry["views"], entry["unique_visitors"]) for day, entry in expected["daily"].items()},
        )
        # A missing older day is still recoverable from the older snapshot, once.
        self.assertEqual(dataset["daily"]["2027-01-01"]["views"], 5)
        self.assertEqual(dataset["totals"]["views_since_tracking"], 18)
        self.assertEqual(dataset["totals"]["missing_days"], 0)

    def test_missing_dates_are_unknown_and_hide_since_tracking_badge(self):
        gap = make_payload(["2027-01-01", "2027-01-03"], [4, 6], [2, 1], top_uniques=2)
        dataset = apply(None, gap, "2027-01-04T00:05:00Z")
        self.assertEqual(dataset["totals"]["observed_days"], 2)
        self.assertEqual(dataset["totals"]["missing_days"], 1)
        self.assertEqual(dataset["totals"]["complete"], False)
        self.assertEqual(dataset["totals"]["views_since_tracking"], 10)
        state = oracle.expected_final_state(
            [snapshot_event(gap, "2027-01-04T00:05:00Z")]
        )
        self.assertIsNone(oracle.expected_badges(state)["since_tracking"])
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, gap, "2027-01-04T00:05:00Z")
            for locale in ("en", "vi"):
                path = root / traffic.badge_relative_path(locale, "since_tracking")
                self.assertFalse(path.exists())
                block = traffic.render_readme_block(dataset, locale)
                self.assertNotIn("repo-views-since-tracking.svg", block)
                self.assertIn("gaps" if locale == "en" else "khoảng trống", block)

        # Explicit zero is stored and closes the gap; missing is not zero.
        zero_fill = make_payload(["2027-01-02"], [0], [0], top_uniques=0)
        events = [
            snapshot_event(gap, "2027-01-04T00:05:00Z"),
            snapshot_event(zero_fill, "2027-01-04T06:05:00Z"),
        ]
        dataset = apply(dataset, zero_fill, "2027-01-04T06:05:00Z")
        expected = oracle.expected_final_state(events)
        self.assertIn("2027-01-02", dataset["daily"])
        self.assertEqual(dataset["daily"]["2027-01-02"]["views"], 0)
        self.assertEqual(dataset["totals"]["missing_days"], 0)
        self.assertEqual(dataset["totals"]["complete"], True)
        self.assertEqual(dataset["totals"]["views_since_tracking"], expected["totals"]["views_since_tracking"])
        self.assertEqual(oracle.expected_badges(expected)["since_tracking"], 10)

    def test_malformed_api_responses_are_not_zero(self):
        good = full_window("2026-12-19")
        bad_payloads = [
            {},
            {"count": 0, "uniques": 0},
            {"count": -1, "uniques": 0, "views": []},
            {"count": 1, "uniques": True, "views": []},
            {"count": 2, "uniques": 3, "views": []},
            {"count": 1, "uniques": 1, "views": [{"timestamp": "2027-01-01T00:00:00Z", "count": 1, "uniques": 2}]},
            {"count": 0, "uniques": 0, "views": "not-a-list"},
            {"count": 1, "uniques": 1, "views": []},
        ]
        mismatch = full_window("2026-12-19")
        mismatch["count"] += 1
        bad_payloads.append(mismatch)
        bad_payloads.append(
            {"count": 1, "uniques": 1, "views": [{"timestamp": "2027-01-01T00:00:00Z", "count": 1, "uniques": 1}]}
        )
        bad_payloads[-1]["views"][0]["timestamp"] = "2099-01-01T00:00:00Z"
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            initial = collect(root, good, "2027-01-02T00:05:00Z")
            before = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            for index, payload in enumerate(bad_payloads):
                with self.subTest(index=index):
                    result = traffic.collect_and_update(
                        root,
                        token="test-token",
                        now=utc("2027-01-02T06:05:00Z"),
                        fetcher=lambda url, token, now, payload=payload: copy.deepcopy(payload),
                    )
                    self.assertTrue(result["failed"])
                    self.assertTrue(result["error"].startswith("malformed_response:"))
                    self.assertEqual(result["dataset"]["daily"], before["daily"])
                    self.assertEqual(result["dataset"]["window"], before["window"])
                    self.assertEqual(result["dataset"]["collection"]["status"], "stale")
            self.assertEqual(traffic.load_dataset(root / traffic.DATA_RELATIVE)["daily"], before["daily"])
            self.assertNotEqual(initial["changed"], [])

    def test_unique_visitors_use_window_uniques_not_daily_sum(self):
        days = consecutive("2026-12-19", 14)
        counts = [1] * 14
        daily_uniques = [1] * 14  # sum = 14 daily unique visitors, but one person may return
        payload = make_payload(days, counts, daily_uniques, top_uniques=3)
        snapshot = traffic.validate_snapshot(payload, utc("2027-01-02T00:05:00Z"))
        dataset = traffic.apply_snapshot(None, snapshot, "2027-01-02T00:05:00Z")
        self.assertEqual(dataset["window"]["unique_visitors"], 3)
        self.assertEqual(sum(entry["unique_visitors"] for entry in dataset["daily"].values()), 14)
        self.assertEqual(dataset["window"]["views"], 14)
        event = snapshot_event(payload, "2027-01-02T00:05:00Z")
        self.assertEqual(oracle.expected_badges(oracle.expected_final_state([event]))["unique_14d"], 3)
        parsed = parse_badge(badge_bytes("en", "unique_14d", dataset["window"]["unique_visitors"]))
        self.assertEqual(parsed["texts"], [oracle.EXPECTED_LABELS["en"]["unique_14d"], "3"])


class FailureAndPersistenceTests(unittest.TestCase):
    def test_http_statuses_mark_stale_and_keep_last_known_good(self):
        good = full_window("2026-12-19")
        for status in (401, 403, 429, 500, 503):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as folder:
                root = make_root(folder)
                collect(root, good, "2027-01-02T00:05:00Z")
                before = traffic.load_dataset(root / traffic.DATA_RELATIVE)
                badge_bytes_before = {
                    path.relative_to(root): path.read_bytes()
                    for path in (root / "assets" / "traffic").rglob("*.svg")
                }

                def failing(url, token, now, status=status):
                    raise traffic.ApiError(f"http_{status}")

                result = traffic.collect_and_update(
                    root,
                    token="test-token",
                    now=utc("2027-01-02T06:05:00Z"),
                    fetcher=failing,
                )
                dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
                self.assertTrue(result["failed"])
                self.assertEqual(result["error"], f"http_{status}")
                self.assertEqual(dataset["collection"]["status"], "stale")
                self.assertEqual(dataset["collection"]["last_error"], f"http_{status}")
                self.assertEqual(dataset["collection"]["stale_since"], "2027-01-02T06:05:00Z")
                self.assertEqual(dataset["daily"], before["daily"])
                self.assertEqual(dataset["window"], before["window"])
                self.assertEqual(dataset["totals"], before["totals"])
                after = {
                    path.relative_to(root): path.read_bytes()
                    for path in (root / "assets" / "traffic").rglob("*.svg")
                }
                self.assertEqual(after, badge_bytes_before)
                for locale, readme in (("en", "README.md"), ("vi", "README.vi.md")):
                    text = (root / readme).read_text(encoding="utf-8")
                    self.assertIn("stale", text)
                    self.assertIn(f"http_{status}", text)
                fresh, message = traffic.require_fresh(root, utc("2027-01-02T06:06:00Z"))
                self.assertFalse(fresh)
                self.assertIn(f"http_{status}", message)

    def test_network_and_missing_credential_behaviour(self):
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            with self.assertRaises(traffic.MissingCredential):
                traffic.collect_and_update(root, token="", now=utc("2027-01-02T00:00:00Z"))
            self.assertFalse((root / traffic.DATA_RELATIVE).exists())
            with self.assertRaises(traffic.MissingCredential):
                traffic.fetch_snapshot(traffic.API_URL, "", utc("2027-01-02T00:00:00Z"))
            with patch("urllib.request.urlopen", side_effect=traffic.urllib.error.URLError("offline")):
                with self.assertRaises(traffic.ApiError) as caught:
                    traffic.fetch_snapshot(traffic.API_URL, "secret", utc("2027-01-02T00:00:00Z"))
                self.assertEqual(caught.exception.code, "network_error")
            with patch("urllib.request.urlopen", side_effect=TimeoutError()):
                with self.assertRaises(traffic.ApiError) as caught:
                    traffic.fetch_snapshot(traffic.API_URL, "secret", utc("2027-01-02T00:00:00Z"))
                self.assertEqual(caught.exception.code, "network_timeout")
            with patch("urllib.request.urlopen", side_effect=traffic.urllib.error.HTTPError(
                "https://api.github.com/secret-token", 403, "Forbidden", {}, None
            )):
                with self.assertRaises(traffic.ApiError) as caught:
                    traffic.fetch_snapshot(traffic.API_URL, "secret-token", utc("2027-01-02T00:00:00Z"))
                self.assertEqual(caught.exception.code, "http_403")
                self.assertNotIn("secret-token", caught.exception.code)

    def test_recovery_clears_stale_and_repeated_failures_do_not_commit(self):
        good = full_window("2026-12-19")
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, good, "2027-01-02T00:05:00Z")

            def failing(url, token, now):
                raise traffic.ApiError("http_503")

            first_failure = traffic.collect_and_update(
                root, token="test-token", now=utc("2027-01-02T06:05:00Z"), fetcher=failing
            )
            second_failure = traffic.collect_and_update(
                root, token="test-token", now=utc("2027-01-02T12:05:00Z"), fetcher=failing
            )
            self.assertNotEqual(first_failure["changed"], [])
            self.assertEqual(second_failure["changed"], [])
            recovered = collect(root, good, "2027-01-02T18:05:00Z")
            dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(dataset["collection"]["status"], "fresh")
            self.assertIsNone(dataset["collection"]["last_error"])
            self.assertIsNone(dataset["collection"]["stale_since"])
            self.assertEqual(dataset["collection"]["last_success_at"], "2027-01-02T18:05:00Z")
            fresh, _ = traffic.require_fresh(root, utc("2027-01-03T00:00:00Z"))
            self.assertTrue(fresh)
            self.assertNotEqual(recovered["changed"], [])

    def test_missing_credential_stales_existing_last_known_good_and_recovers(self):
        good = full_window("2026-12-19")
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, good, "2027-01-02T00:05:00Z")
            before = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            result = traffic.collect_and_update(
                root, token="", now=utc("2027-01-02T06:05:00Z")
            )
            self.assertTrue(result["failed"])
            self.assertEqual(result["error"], "missing_token")
            self.assertNotEqual(result["changed"], [])
            after = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(after["collection"]["status"], "stale")
            self.assertEqual(after["collection"]["last_error"], "missing_token")
            self.assertEqual(after["window"], before["window"])
            self.assertEqual(after["daily"], before["daily"])
            self.assertEqual(after["totals"], before["totals"])
            for readme in ("README.md", "README.vi.md"):
                text = (root / readme).read_text(encoding="utf-8")
                self.assertIn("stale", text)
                self.assertIn("missing_token", text)
            fresh, message = traffic.require_fresh(root, utc("2027-01-02T06:06:00Z"))
            self.assertFalse(fresh)
            self.assertIn("missing_token", message)
            recovered = collect(root, good, "2027-01-02T12:05:00Z")
            self.assertFalse(recovered["failed"])
            final = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(final["collection"]["status"], "fresh")
            self.assertIsNone(final["collection"]["last_error"])
            self.assertEqual(final["window"], before["window"])

    def test_stale_after_threshold(self):
        good = full_window("2026-12-19")
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, good, "2027-01-02T00:05:00Z")
            fresh, _ = traffic.require_fresh(root, utc("2027-01-03T23:00:00Z"))
            self.assertTrue(fresh)
            stale, message = traffic.require_fresh(root, utc("2027-01-04T01:00:00Z"))
            self.assertFalse(stale)
            self.assertIn("stale after 48h", message)

    def test_interrupted_persistence_leaves_no_torn_file_and_recovers(self):
        initial_payload = full_window("2026-12-19", [0] * 14, [0] * 14, top_uniques=0)
        next_payload = full_window(
            "2026-12-20", [1] * 13 + [4], [1] * 13 + [2], top_uniques=5
        )
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, initial_payload, "2027-01-02T00:05:00Z")
            expected_outputs = None
            # Probe how many files a successful update would replace.
            with tempfile.TemporaryDirectory() as probe_folder:
                probe = make_root(probe_folder)
                collect(probe, initial_payload, "2027-01-02T00:05:00Z")
                step = collect(probe, next_payload, "2027-01-03T00:05:00Z")
                replacements = len(step["changed"])
            self.assertGreater(replacements, 1)
            for fail_at in range(1, replacements + 1):
                with self.subTest(fail_at=fail_at), tempfile.TemporaryDirectory() as case_folder:
                    case_root = make_root(case_folder)
                    collect(case_root, initial_payload, "2027-01-02T00:05:00Z")
                    real_replace = os.replace
                    calls = {"count": 0}

                    def flaky_replace(src, dst):
                        calls["count"] += 1
                        if calls["count"] == fail_at:
                            raise OSError("injected interruption")
                        return real_replace(src, dst)

                    with patch.object(traffic.os, "replace", side_effect=flaky_replace):
                        with self.assertRaises(OSError):
                            collect(case_root, next_payload, "2027-01-03T00:05:00Z")
                    # Every persisted artifact remains individually well-formed.
                    dataset = traffic.load_dataset(case_root / traffic.DATA_RELATIVE)
                    traffic.validate_dataset(dataset)
                    for readme in (case_root / "README.md", case_root / "README.vi.md"):
                        text = readme.read_text(encoding="utf-8")
                        self.assertEqual(text.count(traffic.START), 1)
                        self.assertEqual(text.count(traffic.END), 1)
                    for svg in (case_root / "assets" / "traffic").rglob("*.svg"):
                        ET.fromstring(svg.read_bytes())
                    self.assertEqual(list(case_root.rglob("*.tmp")), [])
                    # The next render reconciles every derived file to the source dataset.
                    traffic.render_only(case_root)
                    expected_outputs = traffic.build_outputs(
                        traffic.load_dataset(case_root / traffic.DATA_RELATIVE), case_root
                    )
                    for relative, data in expected_outputs.items():
                        self.assertEqual((case_root / relative).read_bytes(), data)
                    self.assertEqual(traffic.render_only(case_root), [])

    def test_concurrent_updates_keep_both_observations(self):
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            script = (
                "import copy, datetime as dt, importlib.util, sys, time\n"
                "from pathlib import Path\n"
                "spec = importlib.util.spec_from_file_location('traffic_mut', sys.argv[1])\n"
                "traffic = importlib.util.module_from_spec(spec); spec.loader.exec_module(traffic)\n"
                "root = Path(sys.argv[2]); day = sys.argv[3]; at = sys.argv[4]\n"
                "def fetcher(url, token, now):\n"
                "    time.sleep(0.4)\n"
                "    return {'count': 1, 'uniques': 1, 'views': [{'timestamp': day + 'T00:00:00Z', 'count': 1, 'uniques': 1}]}\n"
                "traffic.collect_and_update(root, token='synthetic', now=dt.datetime.strptime(at, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc), fetcher=fetcher)\n"
            )
            env = dict(os.environ)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            commands = [
                [sys.executable, "-c", script, str(ROOT / "scripts" / "update_traffic.py"), str(root),
                 "2027-01-01", "2027-01-02T00:05:00Z"],
                [sys.executable, "-c", script, str(ROOT / "scripts" / "update_traffic.py"), str(root),
                 "2027-01-02", "2027-01-02T00:05:01Z"],
            ]
            processes = [subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for command in commands]
            for process in processes:
                stdout, stderr = process.communicate(timeout=60)
                self.assertEqual(process.returncode, 0, (stdout, stderr))
            dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(sorted(dataset["daily"]), ["2027-01-01", "2027-01-02"])
            self.assertEqual(dataset["daily"]["2027-01-01"]["views"], 1)
            self.assertEqual(dataset["daily"]["2027-01-02"]["views"], 1)
            self.assertEqual(dataset["window"]["end"], "2027-01-02")

    def test_secret_is_never_written_or_logged(self):
        good = full_window("2026-12-19")
        secret = "ghp_SYNTHETIC_SECRET_1234567890"
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, good, "2027-01-02T00:05:00Z")

            def leaking_fetcher(url, token, now):
                raise RuntimeError(f"upstream failure for token {token}")

            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                result = traffic.collect_and_update(
                    root, token=secret, now=utc("2027-01-02T06:05:00Z"), fetcher=leaking_fetcher
                )
            self.assertTrue(result["failed"])
            self.assertEqual(result["error"], "collection_error")
            dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(dataset["collection"]["last_error"], "collection_error")
            haystack = stdout.getvalue() + stderr.getvalue()
            for path in root.rglob("*"):
                if path.is_file():
                    haystack += path.read_bytes().decode("utf-8", "ignore")
            self.assertNotIn(secret, haystack)
            self.assertNotIn("upstream failure", haystack)

    def test_render_only_reconciles_and_check_fresh_handles_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            fresh, message = traffic.require_fresh(root, utc("2027-01-02T00:00:00Z"))
            self.assertFalse(fresh)
            self.assertIn("missing", message)
            with self.assertRaises(traffic.DatasetError):
                traffic.render_only(root)
            collect(root, full_window("2026-12-19"), "2027-01-02T00:05:00Z")
            badge = root / traffic.badge_relative_path("en", "views_14d")
            badge.write_bytes(b"tampered")
            changed = traffic.render_only(root)
            self.assertIn(traffic.badge_relative_path("en", "views_14d"), changed)
            self.assertEqual(traffic.render_only(root), [])


class ReadmeAndBadgeContractTests(unittest.TestCase):
    def test_bilingual_naming_no_profile_claim_and_badge_values(self):
        good = full_window("2026-12-19", [1] * 14, [1] * 14, top_uniques=3)
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            result = collect(root, good, "2027-01-02T00:05:00Z")
            dataset = result["dataset"]
            state = oracle.expected_final_state([snapshot_event(good, "2027-01-02T00:05:00Z")])
            expected_values = oracle.expected_badges(state)
            self.assertEqual(expected_values, {"views_14d": 14, "unique_14d": 3, "since_tracking": 14})
            for locale, readme_name in (("en", "README.md"), ("vi", "README.vi.md")):
                text = (root / readme_name).read_text(encoding="utf-8")
                for forbidden in oracle.FORBIDDEN_PUBLIC_CLAIMS:
                    self.assertNotIn(forbidden, text)
                block = text.split(traffic.START, 1)[1].split(traffic.END, 1)[0]
                for key, value in expected_values.items():
                    self.assertIsNotNone(value)
                    alt = oracle.EXPECTED_ALTS[locale][key]
                    image_path = f"assets/traffic/{locale}/{oracle.EXPECTED_FILES[key]}?v={traffic.data_revision(dataset)}"
                    self.assertIn(f"![{alt}]({image_path})", block)
                    parsed = parse_badge((root / "assets" / "traffic" / locale / oracle.EXPECTED_FILES[key]).read_bytes())
                    self.assertEqual(parsed["texts"], [oracle.EXPECTED_LABELS[locale][key], f"{value:,}"])
                    self.assertEqual(parsed["title"], f"{oracle.EXPECTED_LABELS[locale][key]}: {value:,}")
                    self.assertNotIn("profile views", (parsed["desc"] or "").lower())
                self.assertNotIn("Status: stale", block)
                self.assertNotIn("Trạng thái: stale", block)
                self.assertIn("2027-01-02 00:05 UTC", block)
                self.assertIn("Repository" if locale == "en" else "repository", block)
                self.assertIn("not the github.com/altsun profile page" if locale == "en" else "không phải lượt xem trang hồ sơ github.com/altsun", block)

    def test_badge_svg_is_passive_and_has_no_external_refs(self):
        for locale in ("en", "vi"):
            for key in ("views_14d", "unique_14d", "since_tracking"):
                data = badge_bytes(locale, key, 1234567)
                root = ET.fromstring(data)
                self.assertEqual(root.tag, NS + "svg")
                for node in root.iter():
                    self.assertIn(node.tag, {NS + name for name in ("svg", "title", "desc", "clipPath", "rect", "g", "text")})
                    for name, value in node.attrib.items():
                        self.assertFalse("href" in name or name.lower().startswith("on") or name == "style")
                        self.assertFalse("http:" in value or "https:" in value or "var(" in value)
                        for match in re.finditer(r"url\(([^)]*)\)", value):
                            self.assertTrue(match.group(1).startswith("#"), value)
                parsed = parse_badge(data)
                self.assertEqual(parsed["texts"], [oracle.EXPECTED_LABELS[locale][key], "1,234,567"])

    def test_traffic_block_crlf_and_other_partition_preserved(self):
        good = full_window("2026-12-19")
        for eol in ("\n", "\r\n"):
            with self.subTest(eol=repr(eol)), tempfile.TemporaryDirectory() as folder:
                root = make_root(folder, eol=eol)
                # Add an unrelated statistics partition that the traffic updater must not touch.
                stats_start, stats_end = "<!-- STATS:START -->", "<!-- STATS:END -->"
                for name in ("README.md", "README.vi.md"):
                    path = root / name
                    data = path.read_bytes().decode("utf-8")
                    path.write_bytes((data + f"{stats_start}{eol}stats body{eol}{stats_end}{eol}").encode("utf-8"))
                before = {name: (root / name).read_bytes() for name in ("README.md", "README.vi.md")}
                collect(root, good, "2027-01-02T00:05:00Z")
                for name in ("README.md", "README.vi.md"):
                    text = (root / name).read_bytes().decode("utf-8")
                    self.assertIn(stats_start, text)
                    self.assertIn(f"stats body{eol}{stats_end}", text)
                    self.assertEqual(text.split(stats_start, 1)[0].replace("\r\n", "\n").count("\n") > 0, True)
                    original_prefix = before[name].decode("utf-8").split(traffic.START, 1)[0]
                    self.assertTrue(text.startswith(original_prefix))
                    self.assertEqual(text.count(traffic.START), 1)
                    self.assertEqual(text.count(traffic.END), 1)
                # Applying an unchanged snapshot must not rewrite the CRLF/LF files.
                changed = collect(root, good, "2027-01-02T06:05:00Z")["changed"]
                self.assertEqual(changed, [])

    def test_stale_and_incomplete_last_known_good_artifacts_pass_preflight(self):
        # Regression: a handled API failure commits a valid stale dataset. The
        # pre-collection unittest and verification checker must accept that
        # last-known-good state so a later run can collect and recover.
        good = full_window("2026-12-19")

        # Failure before any successful collection: stale empty placeholder must
        # also pass preflight so the next run can recover.
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)

            def failing_first(url, token, now):
                raise traffic.ApiError("http_503")

            traffic.collect_and_update(
                root, token="test-token", now=utc("2027-01-02T00:05:00Z"), fetcher=failing_first
            )
            empty = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertIsNone(empty["window"])
            self.assertIsNone(empty["collection"]["last_success_at"])
            self.assertEqual(empty["collection"]["status"], "stale")
            traffic_check.verify_actual_artifacts(root)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(traffic_check.main(["--root", str(root)]), 0)
            recovered = collect(root, good, "2027-01-06T00:05:00Z")
            self.assertFalse(recovered["failed"])
            self.assertEqual(
                traffic.load_dataset(root / traffic.DATA_RELATIVE)["collection"]["status"], "fresh"
            )

        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, good, "2027-01-02T00:05:00Z")

            def failing(url, token, now):
                raise traffic.ApiError("http_503")

            traffic.collect_and_update(
                root, token="test-token", now=utc("2027-01-02T06:05:00Z"), fetcher=failing
            )
            stale = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(stale["collection"]["status"], "stale")
            traffic_check.verify_actual_artifacts(root)  # must accept last-known-good stale state
            expected = traffic.build_outputs(stale, root)
            for relative, data in expected.items():
                self.assertEqual((root / relative).read_bytes(), data)
            recovered = collect(root, good, "2027-01-02T12:05:00Z")
            self.assertFalse(recovered["failed"])
            self.assertEqual(
                traffic.load_dataset(root / traffic.DATA_RELATIVE)["collection"]["status"], "fresh"
            )

        gap = make_payload(["2027-01-01", "2027-01-03"], [4, 6], [2, 1], top_uniques=2)
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, gap, "2027-01-04T00:05:00Z")
            dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertFalse(dataset["totals"]["complete"])
            traffic_check.verify_actual_artifacts(root)  # hidden since-tracking badge is valid
            for locale, readme_name in (("en", "README.md"), ("vi", "README.vi.md")):
                block = (root / readme_name).read_text(encoding="utf-8").split(
                    traffic.START, 1
                )[1].split(traffic.END, 1)[0]
                self.assertNotIn("repo-views-since-tracking.svg", block)
                self.assertIn("repo-views-14d.svg", block)

    def test_zero_value_empty_window_has_no_none_caption(self):
        payload = {"count": 0, "uniques": 0, "views": []}
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder)
            collect(root, payload, "2027-01-02T00:05:00Z")
            dataset = traffic.load_dataset(root / traffic.DATA_RELATIVE)
            self.assertEqual(dataset["window"]["days"], 0)
            self.assertEqual(dataset["totals"]["observed_days"], 0)
            for locale in ("en", "vi"):
                block = traffic.render_readme_block(dataset, locale)
                self.assertNotIn("None", block)
                self.assertIn("repo-views-14d.svg", block)
                self.assertIn("unique-visitors-14d.svg", block)
                self.assertNotIn("repo-views-since-tracking.svg", block)
                self.assertIn(
                    "No UTC daily history" if locale == "en" else "Chưa quan sát được ngày UTC nào",
                    block,
                )
            traffic_check.verify_actual_artifacts(root)

    def test_traffic_markers_errors_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "README.md").write_bytes(b"# no markers\n")
            (root / "README.vi.md").write_bytes(b"# no markers\n")
            with self.assertRaises(ValueError):
                collect(root, full_window("2026-12-19"), "2027-01-02T00:05:00Z")
            self.assertFalse((root / traffic.DATA_RELATIVE).exists())


class ActualRepositoryContractTests(unittest.TestCase):
    def test_actual_dataset_badges_and_readmes_match(self):
        dataset_path = ROOT / traffic.DATA_RELATIVE
        self.assertTrue(dataset_path.exists(), "committed traffic dataset is required")
        dataset = traffic.load_dataset(dataset_path)
        self.assertIn(dataset["collection"]["status"], ("fresh", "stale"))
        state = {
            "window": dataset["window"],
            "daily": {
                day: {"views": entry["views"], "unique_visitors": entry["unique_visitors"]}
                for day, entry in dataset["daily"].items()
            },
            "totals": dataset["totals"],
            "status": dataset["collection"]["status"],
        }
        expected_values = oracle.expected_badges(state)
        self.assertEqual(dataset["totals"], oracle._totals(state["daily"]))
        for locale, readme_name in (("en", "README.md"), ("vi", "README.vi.md")):
            raw = (ROOT / readme_name).read_bytes()
            text = raw.decode("utf-8")
            for forbidden in oracle.FORBIDDEN_PUBLIC_CLAIMS:
                self.assertNotIn(forbidden, text)
            self.assertEqual(text.count(traffic.START), 1)
            self.assertEqual(text.count(traffic.END), 1)
            block = text.split(traffic.START, 1)[1].split(traffic.END, 1)[0]
            for key, value in expected_values.items():
                path = f"assets/traffic/{locale}/{oracle.EXPECTED_FILES[key]}"
                if value is None:
                    self.assertNotIn(oracle.EXPECTED_FILES[key], block)
                    continue
                self.assertIsNotNone(value)
                self.assertIn(
                    f"![{oracle.EXPECTED_ALTS[locale][key]}]({path}?v={traffic.data_revision(dataset)})",
                    block,
                )
                parsed = parse_badge((ROOT / path).read_bytes())
                self.assertEqual(parsed["texts"], [oracle.EXPECTED_LABELS[locale][key], f"{value:,}"])
            expected = traffic.build_outputs(dataset, ROOT)
            self.assertEqual((ROOT / readme_name).read_bytes(), expected[readme_name])
            for key in ("views_14d", "unique_14d"):
                relative = traffic.badge_relative_path(locale, key)
                if relative in expected:
                    self.assertEqual((ROOT / relative).read_bytes(), expected[relative])
        self.assertIn("GitHub REST Traffic API", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("GitHub REST Traffic API", (ROOT / "README.vi.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
