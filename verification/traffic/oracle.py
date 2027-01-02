"""Independent reference oracle for the GitHub Traffic badge pipeline.

This module is intentionally independent of scripts/update_traffic.py. It
derives expected state from the documented Traffic API contract and the full
event history using a batch algorithm: for each UTC day, take the observation
with the greatest collection timestamp; for the 14-day window, take the
snapshot with the greatest collection timestamp. It never imports or calls the
implementation under test.
"""

from __future__ import annotations

import datetime as dt
import re

DAY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})T00:00:00Z$")


class OracleConflict(Exception):
    pass


def _utc(text: str) -> dt.datetime:
    return dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def _normalize(event: dict) -> dict:
    payload = event["payload"]
    rows = []
    for row in payload["views"]:
        match = DAY_RE.fullmatch(row["timestamp"])
        if not match:
            raise ValueError("oracle only accepts documented midnight-UTC timestamps")
        rows.append(
            {
                "day": match.group(1),
                "views": int(row["count"]),
                "unique_visitors": int(row["uniques"]),
            }
        )
    rows.sort(key=lambda item: item["day"])
    window = None
    if rows:
        window = {
            "start": rows[0]["day"],
            "end": rows[-1]["day"],
            "days": len(rows),
            "views": int(payload["count"]),
            "unique_visitors": int(payload["uniques"]),
        }
    elif int(payload["count"]) == 0 and int(payload["uniques"]) == 0:
        window = {"start": None, "end": None, "days": 0, "views": 0, "unique_visitors": 0}
    return {
        "observed_at": event["observed_at"],
        "rows": rows,
        "window": window,
    }


def _totals(daily: dict) -> dict:
    if not daily:
        return {
            "views_since_tracking": None,
            "tracking_started": None,
            "tracking_through": None,
            "observed_days": 0,
            "missing_days": 0,
            "complete": False,
        }
    days = sorted(daily)
    first = dt.date.fromisoformat(days[0])
    last = dt.date.fromisoformat(days[-1])
    span = (last - first).days + 1
    missing = span - len(days)
    return {
        "views_since_tracking": sum(daily[day]["views"] for day in days),
        "tracking_started": days[0],
        "tracking_through": days[-1],
        "observed_days": len(days),
        "missing_days": missing,
        "complete": missing == 0,
    }


def expected_final_state(events: list) -> dict:
    """Compute expected semantic state from the complete event history."""
    observations = {}
    windows = []
    status = "stale"
    for event in events:
        kind = event.get("kind")
        if kind == "failure":
            status = "stale"
            continue
        if kind != "snapshot":
            raise ValueError("unknown oracle event kind")
        status = "fresh"
        normalized = _normalize(event)
        timestamp = normalized["observed_at"]
        for row in normalized["rows"]:
            observations.setdefault(row["day"], []).append(
                {
                    "observed_at": timestamp,
                    "views": row["views"],
                    "unique_visitors": row["unique_visitors"],
                }
            )
        if normalized["window"] is not None:
            windows.append(
                {
                    "observed_at": timestamp,
                    **normalized["window"],
                }
            )

    daily = {}
    for day, candidates in observations.items():
        by_time = {}
        for item in candidates:
            values = (item["views"], item["unique_visitors"])
            previous = by_time.get(item["observed_at"])
            if previous is not None and previous != values:
                raise OracleConflict(f"conflicting observations for {day}")
            by_time[item["observed_at"]] = values
        latest_time = max(by_time)
        views, uniques = by_time[latest_time]
        daily[day] = {"views": views, "unique_visitors": uniques}

    window = None
    if windows:
        by_time = {}
        for item in windows:
            core = (
                item["start"],
                item["end"],
                item["days"],
                item["views"],
                item["unique_visitors"],
            )
            previous = by_time.get(item["observed_at"])
            if previous is not None and previous != core:
                raise OracleConflict("conflicting window observations")
            by_time[item["observed_at"]] = core
        latest_time = max(by_time)
        start, end, days, views, uniques = by_time[latest_time]
        window = {
            "start": start,
            "end": end,
            "days": days,
            "views": views,
            "unique_visitors": uniques,
        }

    totals = _totals(daily)
    return {
        "daily": daily,
        "window": window,
        "totals": totals,
        "status": status,
    }


def expected_badges(state: dict) -> dict:
    """Return the badge values that must be visible for an oracle state."""
    window = state["window"]
    values = {
        "views_14d": window["views"] if window is not None else None,
        "unique_14d": window["unique_visitors"] if window is not None else None,
        "since_tracking": (
            state["totals"]["views_since_tracking"]
            if state["totals"]["complete"] and state["totals"]["observed_days"] > 0
            else None
        ),
    }
    return values


EXPECTED_LABELS = {
    "en": {
        "views_14d": "Repo views · 14d",
        "unique_14d": "Unique repo visitors · 14d",
        "since_tracking": "Repo views since tracking",
    },
    "vi": {
        "views_14d": "Lượt xem repo · 14 ngày",
        "unique_14d": "Khách truy cập duy nhất · 14 ngày",
        "since_tracking": "Lượt xem repo từ khi theo dõi",
    },
}

EXPECTED_ALTS = {
    "en": {
        "views_14d": "Repository views in the last 14 UTC days",
        "unique_14d": "Unique visitors to github.com/altsun/altsun in the last 14 UTC days",
        "since_tracking": "Repository views since tracking began, summed over observed UTC days",
    },
    "vi": {
        "views_14d": "Lượt xem repository trong 14 ngày UTC gần nhất",
        "unique_14d": "Số khách truy cập duy nhất tới github.com/altsun/altsun trong 14 ngày UTC gần nhất",
        "since_tracking": "Lượt xem repository kể từ khi bắt đầu theo dõi, tổng theo các ngày UTC đã quan sát",
    },
}

EXPECTED_FILES = {
    "views_14d": "repo-views-14d.svg",
    "unique_14d": "unique-visitors-14d.svg",
    "since_tracking": "repo-views-since-tracking.svg",
}

FORBIDDEN_PUBLIC_CLAIMS = (
    "komarev.com/ghpvc",
    "ghpvc",
    "Profile views",
    "Lượt xem hồ sơ",
)
