from tokenmonitor.providers import (
    normalize_usage_buckets,
    peak_bucket_tokens,
    sum_numbers,
    window,
    worst_state,
)


def test_window_derives_remaining_and_level():
    w = window('five hour', used=71, seconds=18000)
    assert w['remainingPercent'] == 29
    assert w['level'] == 'warning'


def test_worst_state():
    assert worst_state([{'level': 'ok'}, {'level': 'warning'}]) == 'warning'
    assert worst_state([{'level': 'critical'}]) == 'critical'
    assert worst_state([], force_critical=True) == 'critical'


def test_sum_numbers_nested():
    payload = {'a': {'input_tokens': 10}, 'b': [{'output_tokens': 5}, {'ignored': 100}]}
    assert sum_numbers(payload, {'input_tokens', 'output_tokens'}) == 15


def test_anthropic_bucket_normalization_is_flexible():
    payload = {'data': [{'starting_at': '2026-07-01T00:00:00Z', 'results': [{'input_tokens': 10, 'output_tokens': 3}]}]}
    buckets = normalize_usage_buckets(payload)
    assert buckets == [{'start_date': '2026-07-01', 'tokens': 13}]
    assert peak_bucket_tokens(buckets) == 13
