from __future__ import annotations

import csv
from io import StringIO

from tokenmonitor.history import build_usage_rows, changelog_events, csv_export, record_snapshot


def sample_snapshot(fetched_at: str, remaining: int) -> dict:
    return {
        "ok": True,
        "fetchedAt": fetched_at,
        "accounts": [
            {
                "ok": True,
                "id": "generic-local",
                "name": "Generic smoke test",
                "provider": "generic_json",
                "windows": [
                    {
                        "name": "reported window",
                        "usedPercent": 100 - remaining,
                        "remainingPercent": remaining,
                        "resetAtIso": "2030-01-01T00:00:00+00:00",
                        "level": "ok",
                    }
                ],
            }
        ],
    }


def test_record_snapshot_appends_one_row_per_provider_window(tmp_path):
    path = tmp_path / "usage-history.jsonl"
    rows = record_snapshot(sample_snapshot("2026-07-08T00:00:00+00:00", 58), path)

    assert len(rows) == 1
    assert rows[0]["provider_id"] == "generic-local"
    assert rows[0]["window_name"] == "reported window"
    assert rows[0]["remaining_percent"] == 58
    assert path.read_text().count("generic-local") == 1


def test_changelog_records_when_remaining_dips_with_timestamp(tmp_path):
    path = tmp_path / "usage-history.jsonl"
    record_snapshot(sample_snapshot("2026-07-08T00:00:00+00:00", 58), path)
    record_snapshot(sample_snapshot("2026-07-08T00:15:00+00:00", 42), path)
    record_snapshot(sample_snapshot("2026-07-08T00:30:00+00:00", 42), path)
    record_snapshot(sample_snapshot("2026-07-08T00:45:00+00:00", 39), path)

    events = changelog_events(path)

    assert [event["event"] for event in events] == ["usage_dipped", "usage_dipped"]
    assert events[0]["observed_at"] == "2026-07-08T00:15:00+00:00"
    assert events[0]["remaining_percent"] == 42
    assert events[0]["previous_remaining_percent"] == 58
    assert events[0]["change_percent"] == -16
    assert events[1]["observed_at"] == "2026-07-08T00:45:00+00:00"


def test_csv_export_is_excel_friendly(tmp_path):
    path = tmp_path / "usage-history.jsonl"
    record_snapshot(sample_snapshot("2026-07-08T00:00:00+00:00", 58), path)
    record_snapshot(sample_snapshot("2026-07-08T00:15:00+00:00", 42), path)

    csv_text = csv_export(path)
    parsed = list(csv.DictReader(StringIO(csv_text)))

    assert parsed[0]["observed_at"] == "2026-07-08T00:00:00+00:00"
    assert parsed[0]["provider_name"] == "Generic smoke test"
    assert parsed[0]["remaining_percent"] == "58"
    assert parsed[1]["used_percent"] == "58"
    assert csv_text.startswith("observed_at,provider_id,provider_name")


def test_build_usage_rows_omits_failed_accounts_and_missing_windows():
    rows = build_usage_rows(
        {
            "fetchedAt": "2026-07-08T00:00:00+00:00",
            "accounts": [
                {"ok": False, "id": "bad", "name": "Bad", "windows": []},
                {"ok": True, "id": "empty", "name": "Empty", "provider": "generic_json", "windows": []},
            ],
        }
    )

    assert rows == []
