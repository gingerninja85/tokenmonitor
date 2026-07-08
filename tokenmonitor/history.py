from __future__ import annotations

import csv
import json
from collections import defaultdict
from io import StringIO
from pathlib import Path
from typing import Any

HISTORY_FIELDS = [
    "observed_at",
    "provider_id",
    "provider_name",
    "provider_type",
    "window_name",
    "used_percent",
    "remaining_percent",
    "level",
    "reset_at",
]


def _number(value: Any) -> int | float | None:
    return value if isinstance(value, int | float) else None


def build_usage_rows(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    observed_at = str(snapshot.get("fetchedAt") or "")
    rows: list[dict[str, Any]] = []
    for account in snapshot.get("accounts", []):
        if not isinstance(account, dict) or not account.get("ok"):
            continue
        provider_id = str(account.get("id") or "provider")
        provider_name = str(account.get("name") or provider_id)
        provider_type = str(account.get("provider") or "unknown")
        for window in account.get("windows", []):
            if not isinstance(window, dict):
                continue
            used = _number(window.get("usedPercent"))
            remaining = _number(window.get("remainingPercent"))
            if used is None and remaining is None:
                continue
            rows.append(
                {
                    "observed_at": observed_at,
                    "provider_id": provider_id,
                    "provider_name": provider_name,
                    "provider_type": provider_type,
                    "window_name": str(window.get("name") or "usage window"),
                    "used_percent": used,
                    "remaining_percent": remaining,
                    "level": str(window.get("level") or "ok"),
                    "reset_at": window.get("resetAtIso") or window.get("resetAt") or "",
                }
            )
    return rows


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def record_snapshot(snapshot: dict[str, Any], path: Path) -> list[dict[str, Any]]:
    rows = build_usage_rows(snapshot)
    if not rows:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    return rows


def usage_history(path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    rows = _read_jsonl(path)
    return rows[-limit:] if limit else rows


def changelog_events(path: Path, limit: int | None = None) -> list[dict[str, Any]]:
    rows = _read_jsonl(path)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row.get("provider_id")), str(row.get("window_name")))].append(row)

    events: list[dict[str, Any]] = []
    for (provider_id, window_name), items in grouped.items():
        previous: dict[str, Any] | None = None
        for row in items:
            if previous is not None:
                remaining = _number(row.get("remaining_percent"))
                previous_remaining = _number(previous.get("remaining_percent"))
                if remaining is not None and previous_remaining is not None and remaining < previous_remaining:
                    events.append(
                        {
                            "event": "usage_dipped",
                            "observed_at": row.get("observed_at"),
                            "provider_id": provider_id,
                            "provider_name": row.get("provider_name"),
                            "provider_type": row.get("provider_type"),
                            "window_name": window_name,
                            "remaining_percent": remaining,
                            "previous_remaining_percent": previous_remaining,
                            "change_percent": remaining - previous_remaining,
                            "used_percent": row.get("used_percent"),
                            "previous_observed_at": previous.get("observed_at"),
                            "level": row.get("level"),
                            "reset_at": row.get("reset_at"),
                        }
                    )
            previous = row
    events.sort(key=lambda event: str(event.get("observed_at") or ""))
    if limit:
        return events[-limit:]
    return events


def csv_export(path: Path) -> str:
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=HISTORY_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for row in _read_jsonl(path):
        writer.writerow(row)
    return output.getvalue()
