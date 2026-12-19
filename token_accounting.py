"""Counter arithmetic. Cached/reasoning tokens are subsets, never extra totals."""
FIELDS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens')


def counter(value):
    if not isinstance(value, dict) or not all(k in value for k in ('input_tokens', 'output_tokens')):
        return None
    result = {}
    for k in FIELDS:
        v = value.get(k, 0)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            return None
        result[k] = v
    if result['cached_input_tokens'] > result['input_tokens'] or result['reasoning_output_tokens'] > result['output_tokens']:
        return None
    return result


def zero():
    return dict.fromkeys(FIELDS, 0)


def add(a, b):
    return {k: a[k] + b[k] for k in FIELDS}


def delta(a, b):
    d = {k: a[k] - b[k] for k in FIELDS}
    return d if all(v >= 0 for v in d.values()) else None


def breakdown(a):
    return dict(a, total_tokens=a['input_tokens'] + a['output_tokens'],
                non_cached_input_tokens=a['input_tokens'] - a['cached_input_tokens'],
                cache_hit_percentage=100 * a['cached_input_tokens'] / a['input_tokens'] if a['input_tokens'] else 0)
