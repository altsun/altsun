#!/usr/bin/env python3
"""Formal/bounded verification and mutation controls for traffic badges.

Run from the repository root:

    python -B verification/traffic/check.py

The oracle in verification/traffic/oracle.py is a batch reference model derived
from the documented GitHub Traffic API contract. This script compares the
actual pure state-transition implementation against that oracle over a bounded
finite domain, exercises mutation controls on copies of the real source, and
checks the committed README/SVG/dataset artifacts. It does not call the live
GitHub API and never uses live credentials.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import importlib.util
import itertools
import json
import re
import shutil
import sys
import tempfile
import types
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "verification" / "traffic"))
import oracle  # noqa: E402
import update_traffic as traffic  # noqa: E402

NS = "{http://www.w3.org/2000/svg}"
UTC = dt.timezone.utc
D0, D1, D2 = "2027-01-01", "2027-01-02", "2027-01-03"
T1, T2 = "2027-01-04T00:00:00Z", "2027-01-05T00:00:00Z"


class CheckFailure(AssertionError):
    pass


def make_payload(days, counts, uniques, top_uniques):
    return {
        "count": sum(counts),
        "uniques": top_uniques,
        "views": [
            {"timestamp": f"{day}T00:00:00Z", "count": count, "uniques": unique}
            for day, count, unique in zip(days, counts, uniques)
        ],
    }


def event_snapshot(payload, observed_at):
    return {"kind": "snapshot", "observed_at": observed_at, "payload": copy.deepcopy(payload)}


def event_failure(observed_at, code):
    return {"kind": "failure", "observed_at": observed_at, "code": code}


def actual_state(dataset):
    if dataset is None:
        return {
            "daily": {},
            "window": None,
            "totals": oracle._totals({}),
            "status": "stale",
        }
    window = dataset.get("window")
    return {
        "daily": {
            day: {"views": entry["views"], "unique_visitors": entry["unique_visitors"]}
            for day, entry in dataset.get("daily", {}).items()
        },
        "window": (
            None
            if window is None
            else {
                key: window[key]
                for key in ("start", "end", "days", "views", "unique_visitors")
            }
        ),
        "totals": dataset.get("totals"),
        "status": dataset.get("collection", {}).get("status"),
    }


def run_actual(events, module=traffic):
    dataset = None
    for event in events:
        if event["kind"] == "failure":
            dataset = module.record_failure(dataset, event["observed_at"], event["code"])
        else:
            snapshot = module.validate_snapshot(
                event["payload"], dt.datetime.strptime(event["observed_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            )
            dataset = module.apply_snapshot(dataset, snapshot, event["observed_at"])
    return dataset


def compare_sequence(events, module=traffic):
    actual = None
    oracle_result = None
    actual_error = oracle_error = None
    try:
        actual = run_actual(events, module)
    except Exception as exc:  # conflict is an expected rejection in some synthetic sequences
        actual_error = type(exc).__name__
    try:
        oracle_result = oracle.expected_final_state(events)
    except Exception as exc:
        oracle_error = type(exc).__name__
    if oracle_error is not None or actual_error is not None:
        if oracle_error is not None and actual_error is not None:
            return "conflict", None
        return "error", f"actual={actual_error} oracle={oracle_error}"
    if actual_state(actual) != oracle_result:
        return "mismatch", {"actual": actual_state(actual), "expected": oracle_result}
    return "ok", actual_state(actual)


def bounded_model_check():
    print("[1] bounded exhaustive differential model check")
    # Collected windows are chronological by their end date; this mirrors the
    # GitHub API contract (a later collection cannot return an earlier window).
    windows = [(D0,), (D0, D1), (D2,), (D1, D2)]
    patterns = [
        ([0], [0], 0),
        ([1], [0], 1),
        ([1, 0], [0, 0], 0),
        ([2, 1], [2, 1], 1),
    ]
    snapshots = []
    index = 0
    for window in windows:
        for seed_counts, seed_uniques, top_unique in patterns:
            observed_at = (
                dt.datetime(2027, 1, 4, tzinfo=UTC) + dt.timedelta(seconds=index)
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            index += 1
            counts = (seed_counts * 2)[: len(window)]
            uniques = (seed_uniques * 2)[: len(window)]
            for offset, count in enumerate(counts):
                uniques[offset] = min(uniques[offset], count)
            top_unique = min(top_unique, sum(counts))
            payload = make_payload(window, counts, uniques, top_unique)
            snapshots.append(
                {
                    "label": f"{window}@{observed_at}:{counts}/{uniques}/u{top_unique}",
                    "data": event_snapshot(payload, observed_at),
                }
            )
    failures = [
        event_failure("2027-01-04T02:00:00Z", "http_503"),
        event_failure("2027-01-04T02:00:01Z", "http_403"),
    ]
    all_events = [item["data"] for item in snapshots] + failures
    snapshot_events = [item["data"] for item in snapshots]

    counts = {"ok": 0, "conflict": 0, "mismatch": 0, "error": 0}
    witnesses = {key: None for key in ("overlap", "replay", "out_of_order", "missing_gap", "zero_day", "stale", "recovery")}
    distinct_states = {}
    checked_sequences = 0

    def inspect(sequence):
        nonlocal checked_sequences
        status, payload = compare_sequence(sequence)
        counts[status] += 1
        checked_sequences += 1
        if status == "mismatch":
            raise CheckFailure(f"model mismatch for sequence: {sequence}\n{payload}")
        if status == "error":
            raise CheckFailure(f"unexpected model error: {payload}\n{sequence}")
        if status != "ok":
            return
        expected = oracle.expected_final_state(sequence)
        distinct_states[hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()] = expected
        if expected["totals"]["missing_days"] > 0 and witnesses["missing_gap"] is None:
            witnesses["missing_gap"] = sequence
        if any(entry["views"] == 0 for entry in expected["daily"].values()) and expected["daily"] and witnesses["zero_day"] is None:
            witnesses["zero_day"] = sequence
        if expected["status"] == "stale" and witnesses["stale"] is None:
            witnesses["stale"] = sequence

        snapshot_events_in_sequence = [event for event in sequence if event["kind"] == "snapshot"]
        for first, second in itertools.combinations(range(len(sequence)), 2):
            a, b = sequence[first], sequence[second]
            if a["kind"] == b["kind"] == "snapshot":
                if a["observed_at"] == b["observed_at"] and a["payload"] == b["payload"] and witnesses["replay"] is None:
                    witnesses["replay"] = sequence
                if a["observed_at"] > b["observed_at"] and witnesses["out_of_order"] is None:
                    witnesses["out_of_order"] = sequence
                days_a = {row["timestamp"][:10]: row for row in a["payload"]["views"]}
                days_b = {row["timestamp"][:10]: row for row in b["payload"]["views"]}
                for day in set(days_a) & set(days_b):
                    if (days_a[day]["count"], days_a[day]["uniques"]) != (days_b[day]["count"], days_b[day]["uniques"]):
                        if witnesses["overlap"] is None:
                            witnesses["overlap"] = sequence
        for index, event in enumerate(sequence):
            if event["kind"] == "failure":
                if any(later["kind"] == "snapshot" for later in sequence[index + 1:]):
                    if witnesses["recovery"] is None:
                        witnesses["recovery"] = sequence

    # Exhaustive length 0..2 over snapshots + failures.
    inspect([])
    for length in (1, 2):
        for sequence in itertools.product(all_events, repeat=length):
            inspect(list(sequence))
    # Exhaustive length 3 over snapshot events (overlap, replay, out-of-order interactions).
    for sequence in itertools.product(snapshot_events, repeat=3):
        inspect(list(sequence))

    missing = [name for name, witness in witnesses.items() if witness is None]
    if missing:
        raise CheckFailure(f"non-vacuity witnesses unreachable: {missing}")
    print(
        f"    sequences={checked_sequences} ok={counts['ok']} conflicts_expected={counts['conflict']} "
        f"mismatches={counts['mismatch']} errors={counts['error']} distinct_final_states={len(distinct_states)}"
    )
    for name, witness in witnesses.items():
        labels = []
        for event in witness:
            if event["kind"] == "failure":
                labels.append(f"failure({event['code']})")
            else:
                days = [row["timestamp"][:10] for row in event["payload"]["views"]]
                labels.append(f"snap({days[0] if days else 'empty'}..{days[-1] if days else 'empty'},u{event['payload']['uniques']})@{event['observed_at'][8:10]}")
        print(f"    witness[{name}] = {' -> '.join(labels) if labels else 'empty sequence'}")
    return {
        "sequences": checked_sequences,
        "ok": counts["ok"],
        "conflicts_expected": counts["conflict"],
        "mismatches": counts["mismatch"],
        "errors": counts["error"],
        "distinct_final_states": len(distinct_states),
        "witnesses": sorted(witnesses),
    }


def newer_same_value_noop_control():
    """A later identical snapshot must not change persisted bytes or values."""
    payload = make_payload([D0, D1], [1, 2], [1, 1], 2)
    first = event_snapshot(payload, T1)
    later = event_snapshot(payload, "2027-01-04T01:00:00Z")
    once = run_actual([first], traffic)
    twice = run_actual([first, later], traffic)
    if once != twice:
        raise CheckFailure("newer identical snapshot changed persisted dataset")
    expected = oracle.expected_final_state([first, later])
    if actual_state(twice) != expected:
        raise CheckFailure("newer identical snapshot differs from oracle state")
    print("    PASS newer identical snapshot is a byte-level no-op")
    return {"noop": True}


def same_timestamp_conflict_control():
    """A duplicate timestamp with different values must be rejected, not summed."""
    first = event_snapshot(make_payload([D0], [1], [1], 1), T1)
    second = event_snapshot(make_payload([D0], [2], [1], 1), T1)
    try:
        run_actual([first, second], traffic)
    except traffic.SnapshotConflict:
        actual_rejected = True
    else:
        actual_rejected = False
    try:
        oracle.expected_final_state([first, second])
    except oracle.OracleConflict:
        oracle_rejected = True
    else:
        oracle_rejected = False
    if not (actual_rejected and oracle_rejected):
        raise CheckFailure(
            f"same-timestamp conflict control failed: actual={actual_rejected} oracle={oracle_rejected}"
        )
    print("    PASS same-timestamp conflict control: implementation and oracle both reject")
    return {"actual_rejected": actual_rejected, "oracle_rejected": oracle_rejected}


def load_mutant(source, name):
    filename = str(ROOT / "scripts" / "update_traffic.py")
    module = types.ModuleType(f"traffic_mutant_{name}")
    module.__file__ = filename
    exec(compile(source, filename, "exec"), module.__dict__)
    return module


def verify_basic_sequence(module, events, expected_subject):
    status, payload = compare_sequence(events, module)
    if status == "ok":
        return True, "matches oracle"
    if status == "mismatch":
        actual = payload["actual"]
        expected = payload["expected"]
        if actual["daily"] != expected["daily"]:
            return False, f"daily mismatch in {expected_subject}: {actual['daily']} != {expected['daily']}"
        if actual["window"] != expected["window"]:
            return False, f"window mismatch in {expected_subject}: {actual['window']} != {expected['window']}"
        if actual["totals"] != expected["totals"]:
            return False, f"totals mismatch in {expected_subject}"
        if actual["status"] != expected["status"]:
            return False, f"status mismatch in {expected_subject}"
        return False, f"state mismatch in {expected_subject}"
    return False, f"{expected_subject}: {status}: {str(payload)[:500]}"


def verify_naming(module, dataset):
    for locale in ("en", "vi"):
        for key in ("views_14d", "unique_14d", "since_tracking"):
            try:
                data = module.render_badge(locale, key, 7)
                root = ET.fromstring(data)
            except Exception as exc:
                return False, f"badge exception {type(exc).__name__}: {exc}"
            texts = [node.text for node in root.iter(NS + "text")]
            if oracle.EXPECTED_LABELS[locale][key] not in texts:
                return False, f"label mismatch {locale}/{key}: {texts}"
            if any(claim in " ".join(texts) for claim in oracle.FORBIDDEN_PUBLIC_CLAIMS):
                return False, f"forbidden claim in {locale}/{key}"
        try:
            block = module.render_readme_block(dataset, locale)
        except Exception as exc:
            return False, f"readme exception {type(exc).__name__}: {exc}"
        if any(claim in block for claim in oracle.FORBIDDEN_PUBLIC_CLAIMS):
            return False, f"forbidden claim in README block {locale}"
        for key in ("views_14d", "unique_14d"):
            alt = oracle.EXPECTED_ALTS[locale][key]
            if alt not in block:
                return False, f"alt mismatch in README block {locale}/{key}"
    return True, "labels/alts match independent literals and no forbidden claims"


def verify_gap(module, gap_payload, zero_payload):
    events = [event_snapshot(gap_payload, T1)]
    dataset = run_actual(events, module)
    expected = oracle.expected_final_state(events)
    if dataset["totals"] != expected["totals"]:
        return False, f"totals mismatch: {dataset['totals']} != {expected['totals']}"
    if oracle.expected_badges(expected)["since_tracking"] is not None:
        return False, "oracle unexpectedly exposes since-tracking for a gap"
    block = module.render_readme_block(dataset, "en")
    if "repo-views-since-tracking.svg" in block:
        return False, "gap badge rendered for missing dates"
    if dataset["totals"]["missing_days"] != 1 or dataset["totals"]["complete"] is not False:
        return False, "missing dates treated as complete/zero"
    return True, "gap kept unknown and hidden"


def verify_actual_artifacts(root: Path):
    """Independent-from-renderer checks of committed data, READMEs and SVGs."""
    dataset_path = root / "data" / "github-traffic.json"
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    if dataset.get("schema_version") != 1 or dataset.get("repository") != "altsun/altsun":
        raise CheckFailure("dataset identity/schema mismatch")
    provenance = dataset.get("provenance", {})
    if provenance.get("endpoint") != "/repos/altsun/altsun/traffic/views":
        raise CheckFailure("dataset provenance endpoint mismatch")
    daily = {
        day: {"views": entry["views"], "unique_visitors": entry["unique_visitors"]}
        for day, entry in dataset["daily"].items()
    }
    collection = dataset.get("collection", {})
    status = collection.get("status")
    if status not in ("fresh", "stale"):
        raise CheckFailure("committed dataset has invalid collection status")
    last_success = collection.get("last_success_at")
    if last_success is None:
        if status != "stale" or dataset.get("window") is not None or daily:
            raise CheckFailure("dataset without last_success must be stale and empty")
        last_success_display = None
    else:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", last_success):
            raise CheckFailure("committed dataset last_success_at is invalid")
        last_success_display = dt.datetime.strptime(
            last_success, "%Y-%m-%dT%H:%M:%SZ"
        ).strftime("%Y-%m-%d %H:%M UTC")
    if status == "stale":
        if not re.fullmatch(r"[a-z][a-z0-9_]*(?::[a-z0-9_]+)*", collection.get("last_error", "")):
            raise CheckFailure("stale dataset has invalid last_error")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", collection.get("stale_since", "")):
            raise CheckFailure("stale dataset has invalid stale_since")
    elif collection.get("last_error") is not None or collection.get("stale_since") is not None:
        raise CheckFailure("fresh dataset has stale metadata")

    expected_totals = oracle._totals(daily)
    if dataset.get("totals") != expected_totals:
        raise CheckFailure(f"dataset totals mismatch: {dataset.get('totals')} != {expected_totals}")
    state = {
        "daily": daily,
        "window": None if dataset.get("window") is None else {
            key: dataset["window"][key]
            for key in ("start", "end", "days", "views", "unique_visitors")
        },
        "totals": expected_totals,
        "status": status,
    }
    expected_values = oracle.expected_badges(state)
    canonical = json.dumps(
        {"window": dataset.get("window"), "daily": dataset.get("daily"), "totals": dataset.get("totals")},
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    revision = hashlib.sha256(canonical.encode("ascii")).hexdigest()[:12]
    for locale, readme_name in (("en", "README.md"), ("vi", "README.vi.md")):
        text = (root / readme_name).read_text(encoding="utf-8")
        if text.count(traffic.START) != 1 or text.count(traffic.END) != 1:
            raise CheckFailure(f"{readme_name}: marker count")
        for forbidden in oracle.FORBIDDEN_PUBLIC_CLAIMS:
            if forbidden in text:
                raise CheckFailure(f"{readme_name}: forbidden public claim {forbidden!r}")
        block = text.split(traffic.START, 1)[1].split(traffic.END, 1)[0]
        if last_success_display is None:
            placeholder = "not been collected successfully yet" if locale == "en" else "chưa được thu thập thành công"
            if placeholder not in block:
                raise CheckFailure(f"{readme_name}: missing no-data placeholder")
        elif last_success_display not in block:
            raise CheckFailure(f"{readme_name}: missing last update timestamp")
        if "GitHub REST Traffic API" not in block or "verification/traffic/README.md" not in block:
            raise CheckFailure(f"{readme_name}: missing provenance link")
        present = re.findall(r"!\[([^\]]+)\]\(([^)]+)\)", block)
        if len(present) != sum(value is not None for value in expected_values.values()):
            raise CheckFailure(f"{readme_name}: badge count {len(present)}")
        for key, value in expected_values.items():
            relative = f"assets/traffic/{locale}/{oracle.EXPECTED_FILES[key]}"
            alt = oracle.EXPECTED_ALTS[locale][key]
            if value is None:
                if oracle.EXPECTED_FILES[key] in block:
                    raise CheckFailure(f"{readme_name}: hidden {key} is shown")
                continue
            src = f"{relative}?v={revision}"
            if (alt, src) not in present:
                raise CheckFailure(f"{readme_name}: missing/changed {key} image {alt!r} -> {src!r}")
            svg_path = root / relative
            if not svg_path.exists():
                raise CheckFailure(f"{readme_name}: missing {relative}")
            svg = ET.fromstring(svg_path.read_bytes())
            texts = [node.text for node in svg.iter(NS + "text")]
            expected_texts = [oracle.EXPECTED_LABELS[locale][key], f"{value:,}"]
            if texts != expected_texts:
                raise CheckFailure(f"{relative}: badge texts {texts} != {expected_texts}")
            title = svg.findtext(NS + "title")
            if title != f"{oracle.EXPECTED_LABELS[locale][key]}: {value:,}":
                raise CheckFailure(f"{relative}: title mismatch {title!r}")
            desc = svg.findtext(NS + "desc") or ""
            if any(claim in desc for claim in oracle.FORBIDDEN_PUBLIC_CLAIMS):
                raise CheckFailure(f"{relative}: forbidden desc claim")
            for node in svg.iter():
                if node.tag not in {NS + name for name in ("svg", "title", "desc", "clipPath", "rect", "g", "text")}:
                    raise CheckFailure(f"{relative}: disallowed SVG element {node.tag}")
                for attr, attr_value in node.attrib.items():
                    if "href" in attr or attr.lower().startswith("on") or attr == "style":
                        raise CheckFailure(f"{relative}: disallowed SVG attribute {attr}")
                    if "http:" in attr_value or "https:" in attr_value or "var(" in attr_value:
                        raise CheckFailure(f"{relative}: external SVG reference")
                    for match in re.finditer(r"url\(([^)]*)\)", attr_value):
                        if not match.group(1).startswith("#"):
                            raise CheckFailure(f"{relative}: non-local SVG url reference")
    return dataset, expected_values


def negative_artifact_controls(dataset, expected_values):
    print("[3] artifact negative controls (mutations of synthetic README/SVG/dataset must be rejected)")
    controls = []
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for relative in ("README.md", "README.vi.md"):
            (root / relative).write_bytes(
                f"# fixture\n\n{traffic.START}\nold\n{traffic.END}\n\n## After\n".encode("utf-8")
            )
        payload = make_payload([D0, D1], [1, 2], [1, 1], 2)
        traffic.collect_and_update(
            root,
            token="synthetic",
            now=dt.datetime(2027, 1, 4, tzinfo=UTC),
            fetcher=lambda url, token, now: copy.deepcopy(payload),
        )
        # Positive control for the synthetic artifact fixture.
        verify_actual_artifacts(root)
        fixture = json.loads((root / "data" / "github-traffic.json").read_text(encoding="utf-8"))
        fixture_state = {
            "window": fixture["window"],
            "daily": {
                day: {"views": entry["views"], "unique_visitors": entry["unique_visitors"]}
                for day, entry in fixture["daily"].items()
            },
            "totals": fixture["totals"],
            "status": fixture["collection"]["status"],
        }
        fixture_expected = oracle.expected_badges(fixture_state)
        pristine = {
            path.relative_to(root): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file() and path.name != ".github-traffic.lock"
        }

        def restore():
            for path in list(root.rglob("*")):
                if path.is_file() and path.name != ".github-traffic.lock":
                    path.unlink()
            for relative, data in pristine.items():
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)

        def expect_reject(name, mutate):
            mutate(root)
            try:
                verify_actual_artifacts(root)
            except CheckFailure as exc:
                controls.append({"control": name, "rejected": True, "reason": str(exc)})
                print(f"    PASS negative[{name}] rejected: {exc}")
            else:
                controls.append({"control": name, "rejected": False, "reason": "accepted"})
                print(f"    FAIL negative[{name}] was accepted")
            restore()

        def rename_claim(folder):
            path = folder / "README.md"
            text = path.read_text(encoding="utf-8")
            path.write_text(
                text.replace("Repository views in the last 14 UTC days", "Profile views", 1),
                encoding="utf-8",
            )

        def wrong_svg_value(folder):
            key = "views_14d"
            value = fixture_expected[key]
            path = folder / "assets" / "traffic" / "en" / oracle.EXPECTED_FILES[key]
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace(f">{value:,}</text>", f">{value + 1:,}</text>", 1), encoding="utf-8")

        def remove_badge(folder):
            path = folder / "README.vi.md"
            text = path.read_text(encoding="utf-8")
            text = re.sub(r"!\[[^\]]+\]\([^)]*repo-views-14d\.svg[^)]*\)", "", text, count=1)
            path.write_text(text, encoding="utf-8")

        def corrupt_total(folder):
            path = folder / "data" / "github-traffic.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            first = sorted(data["daily"])[0]
            data["daily"][first]["views"] += 1
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        def reintroduce_komarev(folder):
            path = folder / "README.md"
            text = path.read_text(encoding="utf-8")
            path.write_text(text + "\n![Profile views](https://komarev.com/ghpvc/?username=altsun)\n", encoding="utf-8")

        expect_reject("mislabel-repository-as-profile", rename_claim)
        expect_reject("badge-value-mismatch", wrong_svg_value)
        expect_reject("missing-vi-badge", remove_badge)
        expect_reject("dataset-total-mismatch", corrupt_total)
        expect_reject("reintroduced-komarev-badge", reintroduce_komarev)
    if not all(item["rejected"] for item in controls):
        raise CheckFailure("an artifact negative control was accepted")
    return controls

def mutation_controls():
    print("[2] implementation mutation controls (real source text mutations)")
    source = (ROOT / "scripts" / "update_traffic.py").read_text(encoding="utf-8")
    gap_payload = make_payload([D0, D2], [4, 6], [2, 1], 2)
    zero_payload = make_payload([D1], [0], [0], 0)
    overlap_first = make_payload([D0, D1], [1, 1], [1, 1], 1)
    overlap_second = make_payload([D0, D1], [2, 1], [1, 1], 1)
    overlap_events = [event_snapshot(overlap_first, T1), event_snapshot(overlap_second, T2)]
    newer_day = event_snapshot(
        make_payload([D0], [2], [1], 1), "2027-01-05T00:00:00Z"
    )
    uncovered_gap_window = event_snapshot(
        make_payload([D2], [0], [0], 0), "2027-01-05T01:00:00Z"
    )
    older_day = event_snapshot(
        make_payload([D0], [1], [1], 1), "2027-01-04T00:00:00Z"
    )
    out_of_order_events = [newer_day, uncovered_gap_window, older_day]
    unique_days = [D0, D1]
    unique_payload = make_payload(unique_days, [5, 5], [1, 1], top_uniques=1)
    unique_dataset = run_actual([event_snapshot(unique_payload, T1)])
    mislabel_dataset = run_actual([event_snapshot(unique_payload, T1)])

    mutations = [
        {
            "name": "double_count_overlap",
            "old": '        if (existing["views"], existing["unique_visitors"]) != values:\n            daily[day] = {\n                "views": values[0],\n                "unique_visitors": values[1],\n                "observed_at": observed_at,\n            }',
            "new": '        if (existing["views"], existing["unique_visitors"]) != values:\n            daily[day] = {\n                "views": existing["views"] + values[0],\n                "unique_visitors": existing["unique_visitors"] + values[1],\n                "observed_at": observed_at,\n            }',
            "reason": "daily mismatch",
            "verify": lambda mod: verify_basic_sequence(mod, overlap_events, "overlap"),
        },
        {
            "name": "mislabel_profile_views",
            "old": '"label": "Repo views · 14d"',
            "new": '"label": "Profile views · 14d"',
            "reason": "label mismatch",
            "verify": lambda mod: verify_naming(mod, mislabel_dataset),
        },
        {
            "name": "sum_daily_uniques",
            "old": '        "unique_visitors": snapshot["uniques"],',
            "new": '        "unique_visitors": sum(row["uniques"] for row in snapshot["views"]),',
            "reason": "window mismatch",
            "verify": lambda mod: verify_basic_sequence(
                mod,
                [event_snapshot(make_payload([D0, D1], [1, 1], [1, 1], 1), T1)],
                "unique-window",
            ),
        },
        {
            "name": "missing_dates_as_complete_zero",
            "old": "    missing = expected - len(dates)",
            "new": "    missing = 0",
            "reason": "missing",
            "verify": lambda mod: verify_gap(mod, gap_payload, zero_payload),
        },
        {
            "name": "out_of_order_overwrites_newer",
            "old": '        if observed_at < existing["observed_at"]:',
            "new": "        if False:",
            "reason": "mismatch",
            "verify": lambda mod: verify_basic_sequence(mod, out_of_order_events, "out-of-order"),
        },
    ]
    results = []
    for mutation in mutations:
        if source.count(mutation["old"]) != 1:
            raise CheckFailure(
                f"mutation {mutation['name']} target not unique: {source.count(mutation['old'])}"
            )
        mutated_source = source.replace(mutation["old"], mutation["new"], 1)
        mutant = load_mutant(mutated_source, mutation["name"])
        positive_ok, positive_detail = mutation["verify"](traffic)
        if not positive_ok:
            raise CheckFailure(
                f"positive control failed for {mutation['name']}: {positive_detail}"
            )
        verified, detail = mutation["verify"](mutant)
        killed = not verified
        intended = killed and mutation["reason"] in detail
        results.append(
            {
                "mutant": mutation["name"],
                "killed": killed,
                "intended_reason": intended,
                "reason_match": mutation["reason"] in detail,
                "detail": detail[:300],
            }
        )
        print(
            f"    {'KILLED' if killed else 'SURVIVED'} {mutation['name']}: {detail[:220]}"
        )
        if killed and not intended:
            print(f"      WARNING: killed for an unexpected reason (wanted {mutation['reason']!r})")
    if not all(item["killed"] and item["intended_reason"] for item in results):
        raise CheckFailure("a mutant survived or was killed for an unintended reason")
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="Verify first-party traffic badges")
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="repository root whose committed traffic artifacts are verified",
    )
    args = parser.parse_args(argv)
    target_root = Path(args.root).resolve()
    print(f"Implementation root: {ROOT}")
    print(f"Artifact root: {target_root}")
    model = bounded_model_check()
    noop = newer_same_value_noop_control()
    conflict = same_timestamp_conflict_control()
    mutations = mutation_controls()
    print("[4] committed artifacts")
    dataset, expected_values = verify_actual_artifacts(target_root)
    window = dataset.get("window")
    if window is None:
        window_text = "none (no successful collection yet)"
    else:
        window_text = f"{window['start']}..{window['end']} ({window['days']} observed day(s))"
    svg_root = target_root / "assets" / "traffic"
    svg_count = len(list(svg_root.rglob("*.svg"))) if svg_root.exists() else 0
    print(
        f"    dataset valid (status={dataset['collection']['status']}); window={window_text}; "
        f"views_14d={expected_values['views_14d']}; unique_14d={expected_values['unique_14d']}; "
        f"views_since_tracking={expected_values['since_tracking']}; both READMEs and {svg_count} SVG(s) match"
    )
    controls = negative_artifact_controls(dataset, expected_values)
    summary = {
        "model": model,
        "newer_same_value_noop_control": noop,
        "same_timestamp_conflict_control": conflict,
        "mutations": mutations,
        "artifact_negative_controls": controls,
        "actual": {
            "window": dataset["window"],
            "badges": expected_values,
            "observed_days": dataset["totals"]["observed_days"],
            "missing_days": dataset["totals"]["missing_days"],
        },
    }
    print("CHECK SUMMARY " + json.dumps(summary, ensure_ascii=False, sort_keys=True))
    print("ALL TRAFFIC CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CheckFailure as exc:
        print(f"TRAFFIC CHECK FAILED: {exc}", file=sys.stderr)
        sys.exit(1)