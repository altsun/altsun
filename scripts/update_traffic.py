"""Collect first-party GitHub repository traffic and render static badges.

Only GET /repos/altsun/altsun/traffic/views is used. The dataset describes
repository page views for github.com/altsun/altsun, never profile page views
for github.com/altsun. The script uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "altsun/altsun"
API_URL = f"https://api.github.com/repos/{REPOSITORY}/traffic/views"
API_VERSION = "2026-03-10"
DATA_RELATIVE = "data/github-traffic.json"
BADGE_RELATIVE = "assets/traffic"
LOCK_RELATIVE = "data/.github-traffic.lock"
README_RELATIVES = {"en": "README.md", "vi": "README.vi.md"}
START = "<!-- TRAFFIC:START -->"
END = "<!-- TRAFFIC:END -->"
SCHEMA_VERSION = 1
MAX_WINDOW_DAYS = 14
MAX_RESPONSE_BYTES = 1024 * 1024
STALE_AFTER_HOURS = 48
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DAY_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T00:00:00Z$")
ERROR_RE = re.compile(r"^[a-z][a-z0-9_]*(?::[a-z0-9_]+)*$")

PROVENANCE = {
    "provider": "GitHub",
    "api": "REST",
    "endpoint": "/repos/altsun/altsun/traffic/views",
    "url": API_URL,
    "api_version": API_VERSION,
    "documentation": "https://docs.github.com/en/rest/metrics/traffic",
    "scope": (
        "Repository page views for github.com/altsun/altsun only; "
        "not profile page views for github.com/altsun"
    ),
    "window": "Latest 14 UTC days returned by GitHub",
    "timezone": "UTC",
    "retention": (
        "GitHub exposes the last 14 days; this repository persists daily "
        "aggregates from its own successful snapshots."
    ),
}

BADGES = {
    "en": {
        "views_14d": {
            "file": "repo-views-14d.svg",
            "label": "Repo views · 14d",
            "alt": "Repository views in the last 14 UTC days",
            "desc": (
                "Repository page views for github.com/altsun/altsun in the "
                "latest 14-day UTC window reported by the GitHub Traffic API."
            ),
            "color": "#0e75b6",
        },
        "unique_14d": {
            "file": "unique-visitors-14d.svg",
            "label": "Unique repo visitors · 14d",
            "alt": "Unique visitors to github.com/altsun/altsun in the last 14 UTC days",
            "desc": (
                "Unique visitors to the github.com/altsun/altsun repository in "
                "the latest 14-day UTC window reported by GitHub; not additive "
                "across days."
            ),
            "color": "#1a7f37",
        },
        "since_tracking": {
            "file": "repo-views-since-tracking.svg",
            "label": "Repo views since tracking",
            "alt": "Repository views since tracking began, summed over observed UTC days",
            "desc": (
                "Repository page views for github.com/altsun/altsun summed once "
                "per observed UTC day since tracking began."
            ),
            "color": "#6f42c1",
        },
    },
    "vi": {
        "views_14d": {
            "file": "repo-views-14d.svg",
            "label": "Lượt xem repo · 14 ngày",
            "alt": "Lượt xem repository trong 14 ngày UTC gần nhất",
            "desc": (
                "Lượt xem trang repository github.com/altsun/altsun trong cửa "
                "sổ 14 ngày UTC gần nhất do GitHub Traffic API báo cáo."
            ),
            "color": "#0e75b6",
        },
        "unique_14d": {
            "file": "unique-visitors-14d.svg",
            "label": "Khách truy cập duy nhất · 14 ngày",
            "alt": "Số khách truy cập duy nhất tới github.com/altsun/altsun trong 14 ngày UTC gần nhất",
            "desc": (
                "Số khách truy cập duy nhất tới repository github.com/altsun/altsun "
                "trong cửa sổ 14 ngày UTC gần nhất do GitHub báo cáo; không cộng "
                "dồn theo ngày."
            ),
            "color": "#1a7f37",
        },
        "since_tracking": {
            "file": "repo-views-since-tracking.svg",
            "label": "Lượt xem repo từ khi theo dõi",
            "alt": "Lượt xem repository kể từ khi bắt đầu theo dõi, tổng theo các ngày UTC đã quan sát",
            "desc": (
                "Lượt xem trang repository github.com/altsun/altsun, cộng một lần "
                "cho mỗi ngày UTC đã quan sát kể từ khi bắt đầu theo dõi."
            ),
            "color": "#6f42c1",
        },
    },
}

CAPTION_LINK = "verification/traffic/README.md"
DOCS_LINK = "https://docs.github.com/en/rest/metrics/traffic"
REPO_LINK = f"https://github.com/{REPOSITORY}"


class TrafficError(Exception):
    """Base class for handled traffic failures."""


class MissingCredential(TrafficError):
    """Raised when no TRAFFIC_TOKEN is available."""


class DatasetError(TrafficError):
    """Raised when the persisted dataset is malformed."""


class SnapshotConflict(TrafficError):
    """Raised when one observation timestamp has conflicting values."""


class ApiError(TrafficError):
    """A handled collection failure carrying a sanitized code only."""

    def __init__(self, code: str):
        if not ERROR_RE.fullmatch(code):
            code = "collection_error"
        self.code = code
        super().__init__(code)


class ValidationError(ApiError):
    """A malformed API payload carrying a sanitized tag only."""

    def __init__(self, tag: str):
        super().__init__(f"malformed_response:{tag}")


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def as_utc(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def format_utc(value: dt.datetime) -> str:
    return as_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(text: str) -> dt.datetime:
    if not isinstance(text, str) or not TIMESTAMP_RE.fullmatch(text):
        raise ValueError("invalid UTC timestamp")
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=dt.timezone.utc
    )


def parse_date(text: str) -> dt.date:
    if not isinstance(text, str) or not DATE_RE.fullmatch(text):
        raise ValueError("invalid UTC date")
    value = dt.date.fromisoformat(text)
    if value.isoformat() != text:
        raise ValueError("invalid UTC date")
    return value


def display_utc(text: str) -> str:
    return parse_utc(text).strftime("%Y-%m-%d %H:%M UTC")


def _require_int(value, tag: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValidationError(tag)
    return value


def validate_snapshot(payload, observed_at: dt.datetime) -> dict:
    """Validate the documented Traffic API payload and normalize it.

    Missing or partial data is rejected or preserved as absent; it is never
    converted into a zero. An explicit count of zero with count == uniques == 0
    and an empty array is a known zero window.
    """
    if not isinstance(payload, dict):
        raise ValidationError("payload")
    try:
        count = _require_int(payload["count"], "count")
        uniques = _require_int(payload["uniques"], "uniques")
        views = payload["views"]
    except KeyError as exc:
        raise ValidationError("missing_field") from None
    if not isinstance(views, list):
        raise ValidationError("views")
    if len(views) > MAX_WINDOW_DAYS:
        raise ValidationError("too_many_days")
    if uniques > count:
        raise ValidationError("unique_gt_count")

    observed_at = as_utc(observed_at)
    rows = []
    seen = set()
    for entry in views:
        if not isinstance(entry, dict):
            raise ValidationError("view_entry")
        timestamp = entry.get("timestamp")
        if not isinstance(timestamp, str) or not DAY_TIMESTAMP_RE.fullmatch(timestamp):
            raise ValidationError("timestamp")
        try:
            day = parse_date(timestamp[:10])
        except ValueError:
            raise ValidationError("timestamp") from None
        if day > observed_at.date():
            raise ValidationError("future_day")
        day_count = _require_int(entry.get("count"), "day_count")
        day_uniques = _require_int(entry.get("uniques"), "day_uniques")
        if day_uniques > day_count:
            raise ValidationError("day_unique_gt_count")
        if day.isoformat() in seen:
            raise ValidationError("duplicate_day")
        seen.add(day.isoformat())
        rows.append(
            {
                "timestamp": timestamp,
                "count": day_count,
                "uniques": day_uniques,
            }
        )
    rows.sort(key=lambda row: row["timestamp"])

    if rows:
        first = dt.date.fromisoformat(rows[0]["timestamp"][:10])
        last = dt.date.fromisoformat(rows[-1]["timestamp"][:10])
        span = (last - first).days
        if span > MAX_WINDOW_DAYS - 1:
            raise ValidationError("window_too_wide")
        contiguous = len(rows) == span + 1
        if contiguous and len(rows) == MAX_WINDOW_DAYS:
            if sum(row["count"] for row in rows) != count:
                raise ValidationError("count_mismatch")
    else:
        if count != 0 or uniques != 0:
            raise ValidationError("empty_breakdown_nonzero")
        first = last = None

    return {
        "count": count,
        "uniques": uniques,
        "views": rows,
        "start": first.isoformat() if first else None,
        "end": last.isoformat() if last else None,
        "days": len(rows),
    }


def fetch_snapshot(url: str, token: str, now: dt.datetime):
    """Fetch raw JSON from the Traffic API without logging the credential."""
    if not token:
        raise MissingCredential("TRAFFIC_TOKEN is not configured")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": "altsun-profile-traffic-badges",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise ApiError(f"http_{status}")
            body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ApiError("malformed_response:too_large")
        return json.loads(body.decode("utf-8"))
    except ApiError:
        raise
    except urllib.error.HTTPError as exc:
        raise ApiError(f"http_{exc.code}") from None
    except urllib.error.URLError as exc:
        if isinstance(getattr(exc, "reason", None), TimeoutError):
            raise ApiError("network_timeout") from None
        raise ApiError("network_error") from None
    except TimeoutError:
        raise ApiError("network_timeout") from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError("malformed_response:json") from None
    except OSError:
        raise ApiError("network_error") from None


def empty_totals() -> dict:
    return {
        "views_since_tracking": None,
        "tracking_started": None,
        "tracking_through": None,
        "observed_days": 0,
        "missing_days": 0,
        "complete": False,
    }


def compute_totals(daily: dict) -> dict:
    dates = sorted(daily)
    if not dates:
        return empty_totals()
    first = dt.date.fromisoformat(dates[0])
    last = dt.date.fromisoformat(dates[-1])
    if last < first:
        raise DatasetError("daily dates are out of order")
    expected = (last - first).days + 1
    missing = expected - len(dates)
    if missing < 0:
        raise DatasetError("duplicate or invalid daily dates")
    return {
        "views_since_tracking": sum(daily[day]["views"] for day in dates),
        "tracking_started": dates[0],
        "tracking_through": dates[-1],
        "observed_days": len(dates),
        "missing_days": missing,
        "complete": missing == 0,
    }


def new_dataset() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "repository": REPOSITORY,
        "provenance": copy.deepcopy(PROVENANCE),
        "collection": {
            "status": "stale",
            "last_success_at": None,
            "stale_since": None,
            "last_error": None,
        },
        "window": None,
        "daily": {},
        "totals": empty_totals(),
    }


def validate_dataset(dataset) -> dict:
    """Fail closed on a malformed persisted dataset."""
    if not isinstance(dataset, dict):
        raise DatasetError("dataset is not an object")
    if dataset.get("schema_version") != SCHEMA_VERSION:
        raise DatasetError("unsupported schema_version")
    if dataset.get("repository") != REPOSITORY:
        raise DatasetError("unexpected repository")
    provenance = dataset.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("endpoint") != PROVENANCE["endpoint"]:
        raise DatasetError("unexpected provenance endpoint")
    collection = dataset.get("collection")
    if not isinstance(collection, dict):
        raise DatasetError("collection is not an object")
    status = collection.get("status")
    if status not in ("fresh", "stale"):
        raise DatasetError("invalid collection status")
    for field in ("last_success_at", "stale_since"):
        value = collection.get(field)
        if value is not None:
            try:
                parse_utc(value)
            except ValueError:
                raise DatasetError(f"invalid {field}") from None
    last_error = collection.get("last_error")
    if last_error is not None:
        if not isinstance(last_error, str) or not ERROR_RE.fullmatch(last_error):
            raise DatasetError("invalid last_error")
    if status == "fresh" and (last_error is not None or collection.get("stale_since") is not None):
        raise DatasetError("fresh dataset has stale metadata")

    window = dataset.get("window")
    if window is not None:
        if not isinstance(window, dict):
            raise DatasetError("window is not an object")
        try:
            parse_utc(window.get("observed_at"))
        except (ValueError, TypeError):
            raise DatasetError("invalid window observed_at") from None
        for field in ("views", "unique_visitors", "days"):
            value = window.get(field)
            if type(value) is not int or value < 0:
                raise DatasetError(f"invalid window {field}")
        if window["views"] < window["unique_visitors"] or window["days"] > MAX_WINDOW_DAYS:
            raise DatasetError("invalid window values")
        if window["days"] == 0:
            if window.get("start") is not None or window.get("end") is not None:
                raise DatasetError("empty window has dates")
        else:
            try:
                start = parse_date(window.get("start"))
                end = parse_date(window.get("end"))
            except (ValueError, TypeError):
                raise DatasetError("invalid window dates") from None
            if start > end or window["days"] > (end - start).days + 1:
                raise DatasetError("invalid window range")

    daily = dataset.get("daily")
    if not isinstance(daily, dict):
        raise DatasetError("daily is not an object")
    for day, entry in daily.items():
        try:
            parse_date(day)
        except (ValueError, TypeError):
            raise DatasetError("invalid daily date") from None
        if not isinstance(entry, dict):
            raise DatasetError("daily entry is not an object")
        try:
            parse_utc(entry.get("observed_at"))
        except (ValueError, TypeError):
            raise DatasetError("invalid daily observed_at") from None
        views = entry.get("views")
        uniques = entry.get("unique_visitors")
        if type(views) is not int or type(uniques) is not int or views < 0 or uniques < 0 or uniques > views:
            raise DatasetError("invalid daily values")
    expected_totals = compute_totals(daily)
    if dataset.get("totals") != expected_totals:
        raise DatasetError("totals do not match daily observations")
    return dataset


def load_dataset(path: Path):
    if not path.exists():
        return None
    try:
        dataset = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise DatasetError("dataset is not valid UTF-8 JSON") from None
    return validate_dataset(dataset)


def apply_snapshot(dataset, snapshot: dict, observed_at: str) -> dict:
    """Idempotently upsert one validated snapshot by UTC day."""
    parse_utc(observed_at)
    original = copy.deepcopy(dataset) if dataset is not None else None
    base = copy.deepcopy(dataset) if dataset is not None else new_dataset()
    if dataset is not None:
        validate_dataset(base)

    daily = base["daily"]
    existing_window = base.get("window")
    older_window = bool(
        existing_window is not None
        and existing_window.get("end") is not None
        and snapshot["end"] is not None
        and (
            snapshot["end"] < existing_window["end"]
            or (
                snapshot["end"] == existing_window["end"]
                and observed_at < existing_window["observed_at"]
            )
        )
    )
    for row in snapshot["views"]:
        day = row["timestamp"][:10]
        values = (row["count"], row["uniques"])
        existing = daily.get(day)
        if existing is None:
            daily[day] = {
                "views": values[0],
                "unique_visitors": values[1],
                "observed_at": observed_at,
            }
            continue
        covered_by_newer_window = (
            older_window
            and existing_window.get("start") is not None
            and existing_window.get("start") <= day <= existing_window.get("end")
        )
        if covered_by_newer_window:
            continue
        if observed_at < existing["observed_at"]:
            continue
        if observed_at == existing["observed_at"]:
            if (existing["views"], existing["unique_visitors"]) != values:
                raise SnapshotConflict(f"conflicting observation for {day}")
            continue
        if (existing["views"], existing["unique_visitors"]) != values:
            daily[day] = {
                "views": values[0],
                "unique_visitors": values[1],
                "observed_at": observed_at,
            }

    candidate_core = {
        "start": snapshot["start"],
        "end": snapshot["end"],
        "days": snapshot["days"],
        "views": snapshot["count"],
        "unique_visitors": snapshot["uniques"],
    }
    window = base.get("window")
    if window is None:
        base["window"] = {"observed_at": observed_at, **candidate_core}
    else:
        existing_core = {key: window[key] for key in candidate_core}
        newer_window_range = (
            window.get("end") is None and snapshot["end"] is not None
        ) or (
            window.get("end") is not None
            and snapshot["end"] is not None
            and snapshot["end"] > window["end"]
        )
        if older_window:
            pass
        elif newer_window_range:
            if candidate_core != existing_core:
                base["window"] = {"observed_at": observed_at, **candidate_core}
        elif observed_at < window["observed_at"]:
            pass
        elif observed_at == window["observed_at"]:
            if candidate_core != existing_core:
                raise SnapshotConflict("conflicting window observation")
        elif candidate_core != existing_core:
            base["window"] = {"observed_at": observed_at, **candidate_core}

    base["totals"] = compute_totals(daily)
    old_semantic = None
    if original is not None:
        old_semantic = {
            "window": original.get("window"),
            "daily": original.get("daily"),
            "totals": original.get("totals"),
        }
    new_semantic = {
        "window": base.get("window"),
        "daily": base.get("daily"),
        "totals": base.get("totals"),
    }
    old_collection = base["collection"]
    data_changed = old_semantic != new_semantic or original is None
    if data_changed or old_collection.get("status") != "fresh" or old_collection.get("last_success_at") is None:
        previous = old_collection.get("last_success_at") or ""
        base["collection"] = {
            "status": "fresh",
            "last_success_at": max(previous, observed_at),
            "stale_since": None,
            "last_error": None,
        }
    return base


def record_failure(dataset, observed_at: str, code: str) -> dict:
    """Preserve last-known-good values and mark the dataset stale."""
    parse_utc(observed_at)
    if not isinstance(code, str) or not ERROR_RE.fullmatch(code):
        code = "collection_error"
    if dataset is None:
        base = new_dataset()
    else:
        validate_dataset(dataset)
        base = copy.deepcopy(dataset)
    collection = base["collection"]
    if collection.get("status") == "stale" and collection.get("last_error") == code:
        return base
    if collection.get("status") != "stale" or collection.get("stale_since") is None:
        collection["stale_since"] = observed_at
    collection["status"] = "stale"
    collection["last_error"] = code
    return base


def data_revision(dataset: dict) -> str:
    canonical = json.dumps(
        {
            "window": dataset.get("window"),
            "daily": dataset.get("daily"),
            "totals": dataset.get("totals"),
        },
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()[:12]


def dataset_bytes(dataset: dict) -> bytes:
    return (json.dumps(dataset, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def badge_relative_path(locale: str, key: str) -> str:
    return f"{BADGE_RELATIVE}/{locale}/{BADGES[locale][key]['file']}"


def _text_width(text: str, factor: float) -> int:
    return int(len(text) * factor + 16)


def render_badge(locale: str, key: str, value: int) -> bytes:
    if type(value) is not int or value < 0:
        raise ValueError("badge value must be a non-negative integer")
    spec = BADGES[locale][key]
    number = f"{value:,}"
    label = spec["label"]
    label_width = max(46, _text_width(label, 6.4))
    value_width = max(34, _text_width(number, 7.0))
    width = label_width + value_width
    title = html.escape(f"{label}: {number}", quote=True)
    desc = html.escape(spec["desc"], quote=False)
    label_text = html.escape(label, quote=False)
    value_text = html.escape(number, quote=False)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" '
        f'viewBox="0 0 {width} 20" role="img" aria-labelledby="t d">\n'
        f'  <title id="t">{title}</title>\n'
        f'  <desc id="d">{desc}</desc>\n'
        f'  <clipPath id="r"><rect width="{width}" height="20" rx="3"/></clipPath>\n'
        f'  <g clip-path="url(#r)">\n'
        f'    <rect width="{label_width}" height="20" fill="#24292f"/>\n'
        f'    <rect x="{label_width}" width="{value_width}" height="20" fill="{spec["color"]}"/>\n'
        f'  </g>\n'
        f'  <g fill="#fff" text-anchor="middle" font-family="Verdana,DejaVu Sans,sans-serif" font-size="11">\n'
        f'    <text x="{label_width / 2:.1f}" y="14">{label_text}</text>\n'
        f'    <text x="{label_width + value_width / 2:.1f}" y="14">{value_text}</text>\n'
        f'  </g>\n'
        f'</svg>\n'
    )
    return svg.encode("utf-8")


def render_readme_block(dataset: dict, locale: str) -> str:
    validate_dataset(dataset)
    window = dataset.get("window")
    totals = dataset["totals"]
    collection = dataset["collection"]
    revision = data_revision(dataset)
    images = []
    if window is not None:
        for key, value in (
            ("views_14d", window["views"]),
            ("unique_14d", window["unique_visitors"]),
        ):
            spec = BADGES[locale][key]
            path = badge_relative_path(locale, key)
            images.append(f'![{spec["alt"]}]({path}?v={revision})')
    if totals["complete"] and totals["observed_days"] > 0:
        spec = BADGES[locale]["since_tracking"]
        path = badge_relative_path(locale, "since_tracking")
        images.append(f'![{spec["alt"]}]({path}?v={revision})')

    status = collection["status"]
    last_success = collection.get("last_success_at")
    has_history = totals["observed_days"] > 0 and totals.get("tracking_started") is not None
    if locale == "en":
        if window is None:
            caption = (
                "GitHub **repository** traffic data has not been collected successfully yet; "
                f"no values are shown. Source: [GitHub REST Traffic API]({DOCS_LINK}); "
                f"[method and limits]({CAPTION_LINK})."
            )
        else:
            if has_history:
                history_text = (
                    "Since-tracking views sum observed UTC daily views from "
                    f"{totals['tracking_started']} onward (missing days are unknown, never zero; "
                    "the badge is hidden while gaps exist). "
                )
            else:
                history_text = (
                    "No UTC daily history has been observed yet, so the since-tracking badge is not shown. "
                )
            caption = (
                f"GitHub **repository** traffic for [altsun/altsun]({REPO_LINK}) — page views of the "
                "repository, not the github.com/altsun profile page. The 14-day values come from the "
                "latest successful Traffic API window; unique visitors are GitHub's deduplicated count "
                f"for that window and cannot be added across days. {history_text}Last successful data update: "
                f"**{display_utc(last_success)}**; source: [GitHub REST Traffic API]({DOCS_LINK}); "
                f"[method and limits]({CAPTION_LINK})."
            )
            if status != "fresh":
                caption += (
                    f" **Status: stale** — the latest collection failed ({collection['last_error']}); "
                    "last-known-good values are shown."
                )
    else:
        if window is None:
            caption = (
                "Dữ liệu **lưu lượng repository** GitHub chưa được thu thập thành công; không hiển thị "
                f"giá trị nào. Nguồn: [GitHub REST Traffic API]({DOCS_LINK}); "
                f"[phương pháp và giới hạn]({CAPTION_LINK})."
            )
        else:
            if has_history:
                history_text = (
                    "Lượt xem từ khi theo dõi là tổng các "
                    f"ngày UTC đã quan sát từ {totals['tracking_started']} (ngày thiếu được coi là chưa biết, "
                    "không bao giờ là 0; badge bị ẩn khi còn khoảng trống). "
                )
            else:
                history_text = (
                    "Chưa quan sát được ngày UTC nào nên badge từ khi theo dõi chưa được hiển thị. "
                )
            caption = (
                f"**Lưu lượng repository** GitHub của [altsun/altsun]({REPO_LINK}) — lượt xem trang "
                "repository, không phải lượt xem trang hồ sơ github.com/altsun. Số liệu 14 ngày lấy từ "
                "cửa sổ GitHub Traffic API thành công gần nhất; số khách truy cập duy nhất do GitHub khử "
                f"trùng lặp cho cửa sổ đó và không cộng dồn theo ngày. {history_text}Cập nhật dữ liệu thành công gần "
                f"nhất: **{display_utc(last_success)}**; nguồn: [GitHub REST Traffic API]({DOCS_LINK}); "
                f"[phương pháp và giới hạn]({CAPTION_LINK})."
            )
            if status != "fresh":
                caption += (
                    f" **Trạng thái: stale** — lần thu thập gần nhất lỗi ({collection['last_error']}); "
                    "đang hiển thị giá trị tốt nhất gần nhất."
                )

    lines = [START]
    if images:
        lines.extend([" ".join(images), ""])
    lines.extend([caption, END])
    return "\n".join(lines)


def replace_traffic_block(text: str, block: str) -> str:
    eol = "\r\n" if "\r\n" in text else "\n"
    normalized = text.replace("\r\n", "\n")
    if normalized.count(START) != 1 or normalized.count(END) != 1:
        raise ValueError("Expected exactly one TRAFFIC marker pair")
    before, rest = normalized.split(START, 1)
    _, after = rest.split(END, 1)
    updated = before + block + after
    if eol == "\r\n":
        updated = updated.replace("\n", "\r\n")
    return updated


def build_outputs(dataset: dict, root: Path) -> dict:
    validate_dataset(dataset)
    outputs = {DATA_RELATIVE: dataset_bytes(dataset)}
    for locale in ("en", "vi"):
        window = dataset.get("window")
        totals = dataset["totals"]
        if window is not None:
            outputs[badge_relative_path(locale, "views_14d")] = render_badge(
                locale, "views_14d", window["views"]
            )
            outputs[badge_relative_path(locale, "unique_14d")] = render_badge(
                locale, "unique_14d", window["unique_visitors"]
            )
        if totals["complete"] and totals["observed_days"] > 0:
            outputs[badge_relative_path(locale, "since_tracking")] = render_badge(
                locale, "since_tracking", totals["views_since_tracking"]
            )
        readme = Path(root) / README_RELATIVES[locale]
        text = readme.read_bytes().decode("utf-8")
        block = render_readme_block(dataset, locale)
        outputs[README_RELATIVES[locale]] = replace_traffic_block(text, block).encode("utf-8")
    return outputs


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_if_changed(path: Path, data: bytes) -> bool:
    if path.exists() and path.read_bytes() == data:
        return False
    atomic_write(path, data)
    return True


def persist_outputs(root: Path, outputs: dict) -> list:
    root = Path(root)
    order = [DATA_RELATIVE]
    order += sorted(
        key for key in outputs if key.startswith(BADGE_RELATIVE + "/")
    )
    order += [README_RELATIVES["en"], README_RELATIVES["vi"]]
    changed = []
    for relative in order:
        if relative not in outputs:
            continue
        if write_if_changed(root / relative, outputs[relative]):
            changed.append(relative)
    return changed


@contextlib.contextmanager
def file_lock(path: Path, timeout: float = 30.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        if os.name == "nt":
            import msvcrt

            deadline = time.monotonic() + timeout
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise TimeoutError("timed out waiting for traffic lock") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def collect_and_update(
    root: Path = ROOT,
    token: str | None = None,
    now: dt.datetime | None = None,
    fetcher=fetch_snapshot,
    api_url: str = API_URL,
) -> dict:
    """Collect once, merge idempotently, render outputs, and persist atomically."""
    root = Path(root)
    if token is None:
        token = os.environ.get("TRAFFIC_TOKEN", "").strip()
    now = as_utc(now or utc_now()).replace(microsecond=0)
    observed_at = format_utc(now)
    lock_path = root / LOCK_RELATIVE
    with file_lock(lock_path):
        data_path = root / DATA_RELATIVE
        existing = load_dataset(data_path)
        if not token:
            if existing is None:
                raise MissingCredential("TRAFFIC_TOKEN is not configured")
            dataset = record_failure(existing, observed_at, "missing_token")
            outputs = build_outputs(dataset, root)
            changed = persist_outputs(root, outputs)
            return {
                "dataset": dataset,
                "failed": True,
                "error": "missing_token",
                "changed": changed,
            }
        failed = False
        code = None
        try:
            raw = fetcher(api_url, token, now)
            snapshot = validate_snapshot(raw, now)
            dataset = apply_snapshot(existing, snapshot, observed_at)
        except ApiError as exc:
            code = exc.code
            dataset = record_failure(existing, observed_at, code)
            failed = True
        except SnapshotConflict:
            code = "snapshot_conflict"
            dataset = record_failure(existing, observed_at, code)
            failed = True
        except Exception:
            code = "collection_error"
            dataset = record_failure(existing, observed_at, code)
            failed = True
        outputs = build_outputs(dataset, root)
        changed = persist_outputs(root, outputs)
    return {
        "dataset": dataset,
        "failed": failed,
        "error": code,
        "changed": changed,
    }


def render_only(root: Path = ROOT) -> list:
    root = Path(root)
    with file_lock(root / LOCK_RELATIVE):
        dataset = load_dataset(root / DATA_RELATIVE)
        if dataset is None:
            raise DatasetError("dataset is missing")
        outputs = build_outputs(dataset, root)
        return persist_outputs(root, outputs)


def require_fresh(root: Path = ROOT, now: dt.datetime | None = None) -> tuple[bool, str]:
    root = Path(root)
    dataset = load_dataset(root / DATA_RELATIVE)
    if dataset is None:
        return False, "dataset is missing"
    collection = dataset["collection"]
    if collection["status"] != "fresh":
        return False, f"traffic dataset is stale ({collection.get('last_error')})"
    last_success = collection.get("last_success_at")
    if last_success is None:
        return False, "traffic dataset has no successful update"
    now = as_utc(now or utc_now())
    age = now - parse_utc(last_success)
    if age > dt.timedelta(hours=STALE_AFTER_HOURS):
        return False, (
            f"traffic dataset last changed {int(age.total_seconds() // 3600)}h ago; "
            f"stale after {STALE_AFTER_HOURS}h"
        )
    return True, "fresh"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Update first-party repository traffic badges")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--require-fresh", action="store_true", help="exit 1 unless the dataset is fresh")
    group.add_argument("--render-only", action="store_true", help="re-render outputs from the persisted dataset")
    args = parser.parse_args(argv)

    if args.require_fresh:
        try:
            fresh, message = require_fresh(ROOT)
        except (DatasetError, ValueError) as exc:
            print(f"Traffic freshness check failed closed: {type(exc).__name__}", file=sys.stderr)
            return 1
        print(f"Traffic freshness: {message}")
        return 0 if fresh else 1
    if args.render_only:
        try:
            changed = render_only(ROOT)
        except (DatasetError, ValueError, OSError) as exc:
            print(f"Traffic render failed: {type(exc).__name__}", file=sys.stderr)
            return 1
        print(f"Traffic outputs reconciled: {len(changed)} file(s) changed")
        return 0

    token = os.environ.get("TRAFFIC_TOKEN", "").strip()
    try:
        result = collect_and_update(ROOT, token=token)
    except MissingCredential:
        print(
            "TRAFFIC_TOKEN is not configured. Add a fine-grained personal access token "
            "limited to altsun/altsun with repository permission Administration: read.",
            file=sys.stderr,
        )
        return 2
    except (DatasetError, ValueError, OSError) as exc:
        print(f"Traffic update failed closed: {type(exc).__name__}", file=sys.stderr)
        return 1
    dataset = result["dataset"]
    collection = dataset["collection"]
    if result["failed"]:
        if result["error"] == "missing_token":
            print(
                "TRAFFIC_TOKEN is not configured. Add a fine-grained personal access token "
                "limited to altsun/altsun with repository permission Administration: read.",
                file=sys.stderr,
            )
        print(
            f"Traffic collection failed ({result['error']}); last-known-good retained; "
            f"status={collection['status']}; changed={len(result['changed'])}",
            file=sys.stderr,
        )
        if result["error"] == "missing_token":
            return 2
    else:
        window = dataset.get("window")
        print(
            f"Traffic collection ok; status={collection['status']}; "
            f"window={window['start'] if window else None}..{window['end'] if window else None}; "
            f"observed_days={dataset['totals']['observed_days']}; changed={len(result['changed'])}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
