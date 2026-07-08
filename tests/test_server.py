import tokenmonitor.server as server


def test_load_default_provider_configs(monkeypatch):
    monkeypatch.delenv('TOKENMONITOR_PROVIDERS_JSON', raising=False)
    monkeypatch.delenv('TOKENMONITOR_PROVIDERS_FILE', raising=False)
    configs = server.load_provider_configs()
    assert configs[0]['provider'] == 'codex_hermes'


def test_fetch_one_sanitizes_provider_error():
    result = server.fetch_one({'id': 'bad', 'name': 'Bad', 'provider': 'does_not_exist'})
    assert result['ok'] is False
    assert 'Unsupported provider' in result['error']
    assert 'access_token' not in str(result).lower()
