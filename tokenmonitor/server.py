from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .history import changelog_events, csv_export, record_snapshot, usage_history
from .providers import (
    CRITICAL_WARNING_PERCENT,
    HERMES_HOME,
    LOW_WARNING_PERCENT,
    ProviderError,
    fetch_provider,
)

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA_DIR = Path(os.environ.get("TOKENMONITOR_DATA_DIR", Path.cwd() / "data"))
HISTORY_PATH = DATA_DIR / "usage-history.jsonl"
HOST = os.environ.get("TOKENMONITOR_HOST", "127.0.0.1")
PORT = int(os.environ.get("TOKENMONITOR_PORT", "8877"))

DEFAULT_PROVIDERS = [
    {"id": "codex", "name": "OpenAI Codex via Hermes", "provider": "codex_hermes", "auth_path": str(HERMES_HOME / "auth.json"), "pool": "openai-codex", "label": "device_code"},
]


def load_provider_configs() -> list[dict[str, Any]]:
    raw = os.environ.get("TOKENMONITOR_PROVIDERS_JSON")
    if raw:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise RuntimeError("TOKENMONITOR_PROVIDERS_JSON must be a JSON list")
        return parsed
    path = os.environ.get("TOKENMONITOR_PROVIDERS_FILE")
    if path:
        parsed = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        if not isinstance(parsed, list):
            raise RuntimeError("TOKENMONITOR_PROVIDERS_FILE must contain a JSON list")
        return parsed
    return DEFAULT_PROVIDERS


def fetch_one(config: dict[str, Any]) -> dict[str, Any]:
    try:
        return fetch_provider(config)
    except ProviderError as exc:
        return {"ok": False, "provider": config.get("provider", "unknown"), "id": config.get("id", "provider"), "name": config.get("name", config.get("id", "Provider")), "error": str(exc), "state": "critical", "fetchedAt": datetime.now(UTC).isoformat(), "windows": []}


def get_dashboard_data() -> dict[str, Any]:
    accounts = [fetch_one(config) for config in load_provider_configs()]
    states = [a.get("state") for a in accounts if a.get("ok")]
    overall = "ok"
    if any(not a.get("ok") for a in accounts) or any(s == "critical" for s in states):
        overall = "critical"
    elif any(s == "warning" for s in states):
        overall = "warning"
    payload = {"ok": any(a.get("ok") for a in accounts), "state": overall, "fetchedAt": datetime.now(UTC).isoformat(), "thresholds": {"warningPercent": LOW_WARNING_PERCENT, "criticalPercent": CRITICAL_WARNING_PERCENT}, "accounts": accounts}
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "latest.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    record_snapshot(payload, HISTORY_PATH)
    return payload


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[{datetime.now().isoformat(timespec='seconds')}] {self.address_string()} {fmt % args}")

    def json_response(self, code: int, payload: dict[str, Any] | list[dict[str, Any]]) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def text_response(self, code: int, body: str, content_type: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", 'attachment; filename="tokenmonitor-usage-history.csv"')
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    @staticmethod
    def limit_from_query(query: str, default: int = 50) -> int:
        values = parse_qs(query).get("limit", [str(default)])
        try:
            return max(1, min(1000, int(values[0])))
        except (TypeError, ValueError):
            return default

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/usage":
            try:
                self.json_response(200, get_dashboard_data())
            except Exception as exc:
                self.json_response(500, {"ok": False, "error": f"Unexpected dashboard error: {exc}", "fetchedAt": datetime.now(UTC).isoformat()})
            return
        if path == "/api/changelog":
            limit = self.limit_from_query(parsed.query)
            self.json_response(200, changelog_events(HISTORY_PATH, limit=limit))
            return
        if path == "/api/history":
            limit = self.limit_from_query(parsed.query, default=200)
            self.json_response(200, usage_history(HISTORY_PATH, limit=limit))
            return
        if path == "/api/export.csv":
            self.text_response(200, csv_export(HISTORY_PATH), "text/csv; charset=utf-8")
            return
        if path == "/healthz":
            self.json_response(200, {"ok": True, "service": "tokenmonitor"})
            return
        if path == "/":
            self.path = "/index.html"
        return super().do_GET()


def main() -> None:
    STATIC.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    configured = ", ".join(str(c.get("name", c.get("id", "provider"))) for c in load_provider_configs())
    print(f"tokenmonitor listening on http://{HOST}:{PORT}")
    print(f"Providers: {configured}; secrets stay server-side")
    server.serve_forever()


if __name__ == "__main__":
    main()
