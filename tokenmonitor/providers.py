from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes"))
HERMES_AGENT_DIR = Path(os.environ.get("HERMES_AGENT_DIR", HERMES_HOME / "hermes-agent"))
CHATGPT_BACKEND = os.environ.get("TOKENMONITOR_CHATGPT_BACKEND", "https://chatgpt.com/backend-api")
LOW_WARNING_PERCENT = int(os.environ.get("TOKENMONITOR_LOW_WARNING_PERCENT", "70"))
CRITICAL_WARNING_PERCENT = int(os.environ.get("TOKENMONITOR_CRITICAL_WARNING_PERCENT", "88"))


class ProviderError(RuntimeError):
    pass


@dataclass
class Credential:
    account_id: str
    account_name: str
    label: str
    access_token: str
    source: str | None = None
    last_status: str | None = None


def utcnow() -> str:
    return datetime.now(UTC).isoformat()


def b64url_json(segment: str) -> dict[str, Any]:
    segment += "=" * (-len(segment) % 4)
    return json.loads(base64.urlsafe_b64decode(segment.encode("utf-8")))


def jwt_claims(token: str) -> dict[str, Any]:
    try:
        return b64url_json(token.split(".")[1])
    except Exception:
        return {}


def iso_from_epoch(seconds: Any) -> str | None:
    if not isinstance(seconds, int | float):
        return None
    try:
        return datetime.fromtimestamp(int(seconds), tz=UTC).isoformat()
    except Exception:
        return None


def level_from_used(used: int | float | None) -> str:
    if not isinstance(used, int | float):
        return "ok"
    if used >= CRITICAL_WARNING_PERCENT:
        return "critical"
    if used >= LOW_WARNING_PERCENT:
        return "warning"
    return "ok"


def window(name: str, used: Any = None, remaining: Any = None, reset_at: Any = None, reset_after: Any = None, seconds: Any = None) -> dict[str, Any]:
    if isinstance(used, int | float) and remaining is None:
        remaining = max(0, 100 - int(used))
    if isinstance(remaining, int | float) and used is None:
        used = max(0, 100 - int(remaining))
    return {
        "name": name,
        "usedPercent": used if isinstance(used, int | float) else None,
        "remainingPercent": remaining if isinstance(remaining, int | float) else None,
        "resetAt": reset_at if isinstance(reset_at, int | float) else None,
        "resetAtIso": iso_from_epoch(reset_at),
        "resetAfterSeconds": reset_after if isinstance(reset_after, int | float) else None,
        "windowSeconds": seconds if isinstance(seconds, int | float) else None,
        "level": level_from_used(used if isinstance(used, int | float) else None),
    }


def worst_state(windows: list[dict[str, Any]], force_critical: bool = False) -> str:
    if force_critical or any(w.get("level") == "critical" for w in windows):
        return "critical"
    if any(w.get("level") == "warning" for w in windows):
        return "warning"
    return "ok"


def get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:500]
        raise ProviderError(f"HTTP {exc.code}: {body}") from exc
    except Exception as exc:
        raise ProviderError(str(exc)) from exc


def refresh_default_hermes_codex_token(config: dict[str, Any]) -> None:
    auth_path = Path(str(config.get("auth_path", ""))).expanduser()
    if auth_path != (HERMES_HOME / "auth.json"):
        return
    if config.get("pool", "openai-codex") != "openai-codex" or config.get("label", "device_code") != "device_code":
        return
    try:
        if HERMES_AGENT_DIR.exists():
            sys.path.insert(0, str(HERMES_AGENT_DIR))
        from hermes_cli.auth import resolve_codex_runtime_credentials

        resolve_codex_runtime_credentials(force_refresh=True)
    except Exception:
        return


def read_hermes_codex_credential(config: dict[str, Any]) -> Credential:
    refresh_default_hermes_codex_token(config)
    auth_path = Path(str(config.get("auth_path", HERMES_HOME / "auth.json"))).expanduser()
    pool_name = str(config.get("pool", "openai-codex"))
    label = str(config.get("label", ""))
    if not auth_path.exists():
        raise ProviderError(f"Hermes auth file not found: {auth_path}")
    payload = json.loads(auth_path.read_text(encoding="utf-8"))
    pool = payload.get("credential_pool", {}).get(pool_name)
    if not isinstance(pool, list) or not pool:
        raise ProviderError(f"No credential pool found for {pool_name} in {auth_path}")
    chosen = None
    if label:
        chosen = next((entry for entry in pool if isinstance(entry, dict) and entry.get("label") == label), None)
    if chosen is None:
        chosen = next((entry for entry in pool if isinstance(entry, dict)), None)
    if not isinstance(chosen, dict) or not chosen.get("access_token"):
        raise ProviderError(f"No usable Codex credential in {auth_path}")
    return Credential(
        account_id=str(config.get("id") or chosen.get("label") or "codex"),
        account_name=str(config.get("name") or config.get("id") or "Codex"),
        label=str(chosen.get("label") or "unlabelled"),
        access_token=str(chosen["access_token"]),
        source=chosen.get("source"),
        last_status=chosen.get("last_status"),
    )


def codex_headers(cred: Credential) -> dict[str, str]:
    claims = jwt_claims(cred.access_token)
    auth_claim = claims.get("https://api.openai.com/auth") or {}
    chatgpt_account_id = auth_claim.get("chatgpt_account_id")
    headers = {
        "Authorization": f"Bearer {cred.access_token}",
        "Accept": "application/json",
        "User-Agent": "codex_cli_rs/0.0.0 tokenmonitor/0.1",
        "originator": "codex_cli_rs",
    }
    if isinstance(chatgpt_account_id, str) and chatgpt_account_id:
        headers["ChatGPT-Account-Id"] = chatgpt_account_id
    return headers


def fetch_codex_hermes(config: dict[str, Any]) -> dict[str, Any]:
    cred = read_hermes_codex_credential(config)
    headers = codex_headers(cred)
    usage = get_json(f"{CHATGPT_BACKEND.rstrip('/')}/wham/usage", headers=headers)
    profile = get_json(f"{CHATGPT_BACKEND.rstrip('/')}/wham/profiles/me", headers=headers)
    rate = usage.get("rate_limit") if isinstance(usage.get("rate_limit"), dict) else {}
    stats = profile.get("stats") if isinstance(profile.get("stats"), dict) else {}
    metadata = profile.get("metadata") if isinstance(profile.get("metadata"), dict) else {}
    reset_credits = usage.get("rate_limit_reset_credits") if isinstance(usage.get("rate_limit_reset_credits"), dict) else {}
    windows = []
    for raw, name in [(rate.get("primary_window"), "5-hour window"), (rate.get("secondary_window"), "weekly window")]:
        if isinstance(raw, dict):
            windows.append(window(name, raw.get("used_percent"), None, raw.get("reset_at"), raw.get("reset_after_seconds"), raw.get("limit_window_seconds")))
    daily = stats.get("daily_usage_buckets") if isinstance(stats.get("daily_usage_buckets"), list) else []
    state = worst_state(windows, bool(rate.get("limit_reached")))
    return {
        "ok": True,
        "provider": "codex_hermes",
        "id": cred.account_id,
        "name": cred.account_name,
        "fetchedAt": utcnow(),
        "credential": {"label": cred.label, "source": cred.source, "lastStatus": cred.last_status},
        "account": {"planType": usage.get("plan_type"), "allowed": rate.get("allowed"), "limitReached": rate.get("limit_reached"), "reachedType": usage.get("rate_limit_reached_type")},
        "state": state,
        "windows": windows,
        "resetCredits": {"availableCount": reset_credits.get("available_count")},
        "costs": {},
        "tokenStats": {
            "lifetimeTokens": stats.get("lifetime_tokens"),
            "peakDailyTokens": stats.get("peak_daily_tokens"),
            "dailyUsageBuckets": daily[-21:],
            "statsAsOf": metadata.get("stats_as_of"),
            "generatedAt": metadata.get("generated_at"),
        },
    }


def date_range(days: int) -> tuple[str, str]:
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=days)
    return f"{start.isoformat()}T00:00:00Z", f"{end.isoformat()}T00:00:00Z"


def sum_numbers(obj: Any, keys: set[str]) -> int | float:
    total: int | float = 0
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in keys and isinstance(value, int | float):
                total += value
            elif isinstance(value, dict | list):
                total += sum_numbers(value, keys)
    elif isinstance(obj, list):
        for item in obj:
            total += sum_numbers(item, keys)
    return total


def anthropic_headers(api_key: str) -> dict[str, str]:
    return {"x-api-key": api_key, "anthropic-version": "2023-06-01", "Accept": "application/json"}


def fetch_anthropic_admin(config: dict[str, Any]) -> dict[str, Any]:
    api_key_env = str(config.get("api_key_env", "ANTHROPIC_ADMIN_API_KEY"))
    api_key = os.environ.get(api_key_env)
    if not api_key:
        raise ProviderError(f"Missing {api_key_env}; Claude usage requires an Anthropic Admin API key, not a normal Claude API key")
    days = int(config.get("days", 7))
    start, end = date_range(days)
    base = str(config.get("base_url", "https://api.anthropic.com"))
    params = urllib.parse.urlencode({"starting_at": start, "ending_at": end, "bucket_width": "1d"})
    headers = anthropic_headers(api_key)
    usage = get_json(f"{base.rstrip()}/v1/organizations/usage_report/messages?{params}", headers=headers)
    cost = get_json(f"{base.rstrip()}/v1/organizations/cost_report?{params}", headers=headers)
    total_input = sum_numbers(usage, {"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"})
    total_output = sum_numbers(usage, {"output_tokens"})
    total_tokens = total_input + total_output
    total_cost = sum_numbers(cost, {"amount", "cost", "total_cost", "total_gross_cost"})
    buckets = normalize_usage_buckets(usage)
    return {
        "ok": True,
        "provider": "anthropic_admin",
        "id": str(config.get("id", "claude")),
        "name": str(config.get("name", "Claude / Anthropic")),
        "fetchedAt": utcnow(),
        "credential": {"label": api_key_env, "source": "env", "lastStatus": "configured"},
        "account": {"planType": "Claude Platform", "allowed": True, "limitReached": False, "reachedType": None},
        "state": "ok",
        "windows": [window(f"last {days} days", None, None, None, None, days * 86400)],
        "resetCredits": {},
        "costs": {"total": total_cost or None, "currency": cost.get("currency") if isinstance(cost, dict) else None},
        "tokenStats": {"lifetimeTokens": total_tokens or None, "peakDailyTokens": peak_bucket_tokens(buckets), "dailyUsageBuckets": buckets[-21:]},
    }


def normalize_usage_buckets(payload: Any) -> list[dict[str, Any]]:
    raw = []
    if isinstance(payload, dict):
        for key in ("data", "buckets", "results", "usage"):
            if isinstance(payload.get(key), list):
                raw = payload[key]
                break
    elif isinstance(payload, list):
        raw = payload
    buckets = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        start = item.get("starting_at") or item.get("start_time") or item.get("start_date") or item.get("date")
        tokens = sum_numbers(item, {"input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "tokens"})
        if start and tokens:
            buckets.append({"start_date": str(start)[:10], "tokens": int(tokens)})
    return buckets


def peak_bucket_tokens(buckets: list[dict[str, Any]]) -> int | None:
    vals = [b.get("tokens") for b in buckets if isinstance(b.get("tokens"), int | float)]
    return int(max(vals)) if vals else None


def fetch_openrouter_key(config: dict[str, Any]) -> dict[str, Any]:
    api_key_env = str(config.get("api_key_env", "OPENROUTER_API_KEY"))
    api_key = os.environ.get(api_key_env)
    if not api_key:
        raise ProviderError(f"Missing {api_key_env}")
    payload = get_json("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    limit = data.get("limit") if isinstance(data, dict) else None
    usage = data.get("usage") if isinstance(data, dict) else None
    used_percent = None
    remaining_percent = None
    if isinstance(limit, int | float) and limit > 0 and isinstance(usage, int | float):
        used_percent = round((usage / limit) * 100, 2)
        remaining_percent = max(0, round(100 - used_percent, 2))
    windows = [window("credit balance", used_percent, remaining_percent, None, None, None)] if used_percent is not None else []
    return {
        "ok": True,
        "provider": "openrouter_key",
        "id": str(config.get("id", "openrouter")),
        "name": str(config.get("name", "OpenRouter")),
        "fetchedAt": utcnow(),
        "credential": {"label": api_key_env, "source": "env", "lastStatus": "configured"},
        "account": {"planType": "OpenRouter", "allowed": True, "limitReached": False, "reachedType": None},
        "state": worst_state(windows),
        "windows": windows,
        "resetCredits": {},
        "costs": {"usage": usage, "limit": limit},
        "tokenStats": {},
    }


def get_path(payload: Any, dotted: str) -> Any:
    current = payload
    for part in dotted.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def fetch_generic_json(config: dict[str, Any]) -> dict[str, Any]:
    url = str(config.get("url", ""))
    if not url:
        raise ProviderError("generic_json provider needs a url")
    headers = config.get("headers") if isinstance(config.get("headers"), dict) else {}
    payload = get_json(url, headers={str(k): str(v) for k, v in headers.items()})
    path_map = config.get("path_map") if isinstance(config.get("path_map"), dict) else {}
    used = get_path(payload, str(path_map.get("used_percent", "used_percent")))
    remaining = get_path(payload, str(path_map.get("remaining_percent", "remaining_percent")))
    reset_at = get_path(payload, str(path_map.get("reset_at", "reset_at")))
    windows = [window("reported window", used, remaining, reset_at, None, None)]
    return {
        "ok": True,
        "provider": "generic_json",
        "id": str(config.get("id", "generic")),
        "name": str(config.get("name", "Generic provider")),
        "fetchedAt": utcnow(),
        "credential": {"label": "none", "source": "config", "lastStatus": "configured"},
        "account": {"planType": "Generic JSON", "allowed": True, "limitReached": False, "reachedType": None},
        "state": worst_state(windows),
        "windows": windows,
        "resetCredits": {},
        "costs": {},
        "tokenStats": {},
    }


FETCHERS = {
    "codex_hermes": fetch_codex_hermes,
    "anthropic_admin": fetch_anthropic_admin,
    "openrouter_key": fetch_openrouter_key,
    "generic_json": fetch_generic_json,
}


def fetch_provider(config: dict[str, Any]) -> dict[str, Any]:
    provider = str(config.get("provider", "codex_hermes"))
    fetcher = FETCHERS.get(provider)
    if not fetcher:
        raise ProviderError(f"Unsupported provider: {provider}")
    return fetcher(config)
