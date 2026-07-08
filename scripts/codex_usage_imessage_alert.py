#!/usr/bin/env python3
"""Silent Codex usage threshold alerts for the primary 5-hour window.

Outputs one iMessage-ready line only when crossing a configured remaining-quota
threshold. Empty stdout means no alert.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
AUTH_PATH = Path(os.environ.get("CODEX_ALERT_AUTH_PATH", HERMES_HOME / "auth.json"))
POOL_NAME = os.environ.get("CODEX_ALERT_POOL", "openai-codex")
LABEL = os.environ.get("CODEX_ALERT_LABEL", "device_code")
ALERT_THRESHOLDS = tuple(
    int(part.strip())
    for part in os.environ.get("CODEX_ALERT_REMAINING_THRESHOLDS", "30,10").split(",")
    if part.strip()
)
# Backward-compatible single threshold env var. Only used if the new plural form
# is explicitly empty/invalid.
if not ALERT_THRESHOLDS:
    ALERT_THRESHOLDS = (int(os.environ.get("CODEX_ALERT_REMAINING_THRESHOLD", "30")),)
ALERT_THRESHOLDS = tuple(sorted(set(ALERT_THRESHOLDS), reverse=True))
STATE_PATH = Path(os.environ.get("CODEX_ALERT_STATE_PATH", HERMES_HOME / "state" / "codex_usage_alert_state.json"))
BACKEND = os.environ.get("CODEX_CHATGPT_BACKEND", "https://chatgpt.com/backend-api")
TZ = ZoneInfo(os.environ.get("CODEX_ALERT_TZ", "Pacific/Auckland"))
FORCE = "--force" in sys.argv
STATUS = "--status" in sys.argv
HERMES_AGENT_DIR = Path(os.environ.get("HERMES_AGENT_DIR", HERMES_HOME / "hermes-agent"))


def refresh_hermes_codex_token() -> None:
    """Let Hermes refresh the default OpenAI Codex OAuth token before reading it.

    Hermes chat refreshes Codex tokens automatically, but this watchdog used to read
    auth.json directly and spam 401s after the access token expired. Importing the
    Hermes auth resolver keeps the script aligned with the provider path Hermes uses.
    """
    try:
        if HERMES_AGENT_DIR.exists():
            sys.path.insert(0, str(HERMES_AGENT_DIR))
        from hermes_cli.auth import resolve_codex_runtime_credentials

        resolve_codex_runtime_credentials(force_refresh=True)
    except Exception:
        # Fall through to the current token; the HTTP error handler below gives
        # the user-facing diagnosis without exposing secrets.
        return


def b64url_json(segment: str):
    segment += "=" * (-len(segment) % 4)
    return json.loads(base64.urlsafe_b64decode(segment.encode()))


def claims(token: str):
    try:
        return b64url_json(token.split(".")[1])
    except Exception:
        return {}


def read_token():
    data = json.loads(AUTH_PATH.read_text())
    pool = data.get("credential_pool", {}).get(POOL_NAME, [])
    chosen = None
    for entry in pool:
        if isinstance(entry, dict) and entry.get("label") == LABEL:
            chosen = entry
            break
    if chosen is None:
        chosen = next((entry for entry in pool if isinstance(entry, dict)), None)
    if not chosen or not chosen.get("access_token"):
        raise RuntimeError(f"No usable {POOL_NAME}/{LABEL} token in {AUTH_PATH}")
    return chosen["access_token"]


def headers(token: str):
    c = claims(token)
    account_id = (c.get("https://api.openai.com/auth") or {}).get("chatgpt_account_id")
    h = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "codex_cli_rs/0.0.0 hermie-codex-usage-alert/0.1",
        "originator": "codex_cli_rs",
    }
    if account_id:
        h["ChatGPT-Account-Id"] = account_id
    return h


def fetch_usage(token: str):
    req = urllib.request.Request(f"{BACKEND.rstrip('/')}/wham/usage", headers=headers(token))
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def fmt_duration(seconds):
    seconds = max(0, int(seconds or 0))
    h, rem = divmod(seconds, 3600)
    m, _s = divmod(rem, 60)
    return f"{h}h {m}m" if h else f"{m}m"


def load_state() -> dict:
    if not STATE_PATH.exists():
        return {}
    try:
        state = json.loads(STATE_PATH.read_text())
        return state if isinstance(state, dict) else {}
    except Exception:
        return {}


def sent_thresholds_for_window(state: dict, window_key: str) -> set[int]:
    windows = state.get("windows")
    if isinstance(windows, dict):
        entry = windows.get(window_key)
        if isinstance(entry, dict):
            sent = entry.get("sent_thresholds_remaining")
            if isinstance(sent, list):
                return {int(x) for x in sent if isinstance(x, int | float | str)}

    # Backward compatibility with the old state file: if the old script already
    # sent a real 30%-or-lower alert for this reset window, treat the 30%
    # threshold as sent. Ignore old --force/status-test markers above 30%.
    if state.get("last_alert_window") == window_key:
        try:
            old_remaining = int(state.get("last_remaining_percent"))
        except Exception:
            old_remaining = 101
        if old_remaining <= 30:
            return {30}
    return set()


def choose_alert_threshold(remaining: int, sent: set[int]) -> int | None:
    """Return the most urgent unsent configured threshold crossed by remaining %."""
    crossed = [threshold for threshold in ALERT_THRESHOLDS if remaining <= threshold and threshold not in sent]
    if not crossed:
        return None
    return min(crossed)


def record_alert(window_key: str, threshold: int, remaining: int, used: int) -> None:
    state = load_state()
    windows = state.get("windows")
    if not isinstance(windows, dict):
        windows = {}
    entry = windows.get(window_key)
    if not isinstance(entry, dict):
        entry = {}
    sent = sent_thresholds_for_window(state, window_key)
    # If a lower/more urgent threshold fires, mark less-urgent higher thresholds
    # as consumed too. That prevents catch-up spam like sending a 30% warning
    # after the window has already dropped to 10%.
    for configured in ALERT_THRESHOLDS:
        if configured >= int(threshold):
            sent.add(int(configured))
    entry.update({
        "sent_thresholds_remaining": sorted(sent, reverse=True),
        "last_alert_at": datetime.now(TZ).isoformat(),
        "last_threshold_remaining": int(threshold),
        "last_remaining_percent": int(remaining),
        "last_used_percent": int(used),
    })
    windows[window_key] = entry
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps({"windows": windows}, indent=2))


def main():
    try:
        refresh_hermes_codex_token()
        usage = fetch_usage(read_token())
        rate = usage.get("rate_limit") or {}
        primary = rate.get("primary_window") or {}
        used = int(primary.get("used_percent") or 0)
        remaining = max(0, 100 - used)
        reset_after = int(primary.get("reset_after_seconds") or 0)
        reset_at = int(primary.get("reset_at") or 0)
        reset_local = datetime.fromtimestamp(reset_at, TZ).strftime("%a %-I:%M %p") if reset_at else "unknown"
        status_line = (
            f"Codex usage: {remaining}% remaining ({used}% used). "
            f"5-hour window resets in {fmt_duration(reset_after)} at {reset_local}. "
            f"Alerts: one shot at {', '.join(str(t) + '%' for t in ALERT_THRESHOLDS)} remaining."
        )
        if STATUS:
            print(status_line)
            return 0

        window_key = str(reset_at or "unknown")
        threshold = choose_alert_threshold(remaining, sent_thresholds_for_window(load_state(), window_key))
        if FORCE:
            threshold = threshold or next((t for t in ALERT_THRESHOLDS if remaining <= t), ALERT_THRESHOLDS[0])
        if threshold is None:
            return 0

        if not FORCE:
            record_alert(window_key, threshold, remaining, used)

        prefix = f"⚠️ Codex {threshold}% warning"
        print(
            f"{prefix}: {remaining}% remaining ({used}% used). "
            f"5-hour window resets in {fmt_duration(reset_after)} at {reset_local}."
        )
        return 0
    except urllib.error.HTTPError as e:
        print(f"⚠️ Codex usage alert check failed: HTTP {e.code}. Token may need refresh/relogin.")
        return 0
    except Exception as e:
        print(f"⚠️ Codex usage alert check failed: {type(e).__name__}: {e}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
