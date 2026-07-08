# tokenmonitor

Private local dashboard for AI token, quota, and usage telemetry.

`tokenmonitor` started as a Hermes/OpenAI Codex usage dashboard and now supports a provider adapter model for:

- **OpenAI Codex via Hermes OAuth** (`codex_hermes`) — 5-hour and weekly windows, reset credits, token history.
- **Claude / Anthropic Admin API** (`anthropic_admin`) — organization usage and cost reports. Requires an Anthropic Admin API key, not a normal Claude API key.
- **OpenRouter** (`openrouter_key`) — key credit usage/limit.
- **Generic JSON** (`generic_json`) — map any local/proxy/provider JSON endpoint into the dashboard shape.

Secrets never go to the browser. The Python backend reads credentials, queries provider APIs, strips sensitive identifiers, and serves sanitized JSON to the local UI.

![tokenmonitor dashboard screenshot](assets/screenshot.png)

## Quick start

```bash
git clone https://github.com/gingerninja85/tokenmonitor.git
cd tokenmonitor
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
tokenmonitor
```

Open:

```text
http://127.0.0.1:8877/
```

No install version:

```bash
python -m tokenmonitor.server
```

## Configure providers

Copy the example:

```bash
cp examples/providers.example.json providers.json
export TOKENMONITOR_PROVIDERS_FILE="$PWD/providers.json"
```

Then edit `providers.json`.

### OpenAI Codex via Hermes

```json
{
  "id": "codex",
  "name": "OpenAI Codex via Hermes",
  "provider": "codex_hermes",
  "auth_path": "~/.hermes/auth.json",
  "pool": "openai-codex",
  "label": "device_code"
}
```

Requires:

```bash
hermes auth status openai-codex
# if needed:
hermes auth add openai-codex
```

The adapter refreshes the default Hermes Codex token before reading it, matching the way Hermes itself keeps Codex OAuth fresh.

### Claude / Anthropic

Anthropic usage data requires the **Usage and Cost Admin API**.

Important limitations:

- It is unavailable for individual accounts.
- It requires an Admin API key (`sk-ant-admin01-...`) with usage/cost scopes.
- Claude Enterprise uses a different Analytics API; this adapter targets Claude Platform Admin API.

```json
{
  "id": "claude",
  "name": "Claude Platform",
  "provider": "anthropic_admin",
  "api_key_env": "ANTHROPIC_ADMIN_API_KEY",
  "days": 7
}
```

```bash
export ANTHROPIC_ADMIN_API_KEY='sk-ant-admin01-...'
```

### OpenRouter

```json
{
  "id": "openrouter",
  "name": "OpenRouter",
  "provider": "openrouter_key",
  "api_key_env": "OPENROUTER_API_KEY"
}
```

```bash
export OPENROUTER_API_KEY='sk-or-...'
```

### Generic JSON

Use this for Gemini proxies, custom model gateways, local dashboards, or internal usage endpoints.

```json
{
  "id": "generic-local",
  "name": "Generic JSON provider",
  "provider": "generic_json",
  "url": "http://127.0.0.1:9000/usage.json",
  "headers": {},
  "path_map": {
    "used_percent": "usage.used_percent",
    "remaining_percent": "usage.remaining_percent",
    "reset_at": "usage.reset_at"
  }
}
```

## Environment

```bash
TOKENMONITOR_HOST=127.0.0.1
TOKENMONITOR_PORT=8877
TOKENMONITOR_PROVIDERS_FILE=/path/to/providers.json
TOKENMONITOR_PROVIDERS_JSON='[...]'
TOKENMONITOR_LOW_WARNING_PERCENT=70
TOKENMONITOR_CRITICAL_WARNING_PERCENT=88
```

## Usage history, changelog, and CSV export

Every successful `/api/usage` refresh appends sanitized window telemetry to:

```text
data/usage-history.jsonl
```

The history records only dashboard-safe fields:

```text
observed_at, provider_id, provider_name, provider_type, window_name,
used_percent, remaining_percent, level, reset_at
```

No tokens, emails, provider account IDs, or auth headers are written.

Endpoints:

```text
/api/history?limit=200      # recent raw samples
/api/changelog?limit=50     # moments where remaining usage dipped
/api/export.csv             # Excel-friendly CSV export
```

The dashboard's **Usage changelog** panel shows when remaining usage decreased, including the exact timestamp, previous remaining percentage, new remaining percentage, and delta. Use **Download CSV** for Excel, Sheets, pandas, or BI tools.

## Alert script

The repo includes a Hermes cron-friendly Codex alert script:

```bash
cp scripts/codex_usage_imessage_alert.py ~/.hermes/scripts/
chmod +x ~/.hermes/scripts/codex_usage_imessage_alert.py
python3 ~/.hermes/scripts/codex_usage_imessage_alert.py --status
```

Default behavior:

- one warning at 30% remaining in the primary 5-hour Codex window
- one warning at 10% remaining in the same window
- empty stdout otherwise

That empty-stdout behavior is deliberate: Hermes `no_agent=True` cron jobs stay silent when the script prints nothing.

## Privacy guarantees

The dashboard response must not include:

- access tokens
- refresh tokens
- `Authorization` / `Bearer` headers
- email addresses
- user IDs
- provider account IDs

Run the leak check:

```bash
curl -fsS http://127.0.0.1:8877/api/usage > /tmp/tokenmonitor-api.json
python3 - <<'PY'
from pathlib import Path
s = Path('/tmp/tokenmonitor-api.json').read_text().lower()
for forbidden in ['access_token', 'refresh_token', 'authorization', 'bearer', 'email', 'user_id', 'account_id']:
    assert forbidden not in s, forbidden
print('clean')
PY
```

## Development

```bash
python -m pip install -e '.[dev]'
python -m pytest -q
python -m ruff check .
python -m py_compile tokenmonitor/server.py tokenmonitor/providers.py tokenmonitor/history.py scripts/codex_usage_imessage_alert.py
```

## Status

Alpha. Provider APIs change. The Codex/WHAM path is private-ish and may break when ChatGPT/Codex changes its backend. Claude support is based on Anthropic's documented Admin Usage and Cost API.
