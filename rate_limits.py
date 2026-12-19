"""Last-known allowance snapshots from local logs; independent of token totals."""
import math
from datetime import datetime, timezone

STALE_AFTER_SECONDS = 15 * 60


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def window_label(minutes):
    if minutes == 10080:
        return 'Weekly'
    if minutes % 1440 == 0:
        return f'{minutes // 1440}-day'
    if minutes % 60 == 0:
        return f'{minutes // 60}-hour'
    return f'{minutes}-minute'


def parse_snapshot(value, observed_at):
    observed = timestamp(observed_at)
    if not isinstance(value, dict) or observed is None:
        return None
    # Do not mix model-specific limit buckets with the general Codex allowance.
    if value.get('limit_id') not in (None, 'codex'):
        return None
    windows = []
    for slot in ('primary', 'secondary'):
        entry = value.get(slot)
        if not isinstance(entry, dict):
            continue
        used = entry.get('used_percent'); minutes = entry.get('window_minutes')
        if not number(used) or not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
            continue
        reset = entry.get('resets_at')
        if not number(reset) or not 0 < reset <= 253402300799:
            reset = None
        windows.append(dict(label=window_label(minutes), window_minutes=minutes,
                            remaining_percent=max(0, min(100, 100 - used)), resets_at=reset))
    return dict(observed_at=observed_at, observed_timestamp=observed, windows=windows)


def allowance_snapshot(snapshots, current_time=None):
    current_time = datetime.now(timezone.utc).timestamp() if current_time is None else current_time
    latest = max((s for s in snapshots if s is not None), key=lambda s: s['observed_timestamp'], default=None)
    if latest is None or not latest['windows']:
        return dict(status='unavailable', observed_at=latest['observed_at'] if latest else None, windows=[])
    age = max(0, current_time - latest['observed_timestamp'])
    windows = []
    for entry in latest['windows']:
        status = 'expired' if entry['resets_at'] is not None and current_time >= entry['resets_at'] else 'stale' if age > STALE_AFTER_SECONDS else 'fresh'
        windows.append(dict(entry, status=status))
    return dict(status='fresh' if all(w['status'] == 'fresh' for w in windows) else 'stale',
                observed_at=latest['observed_at'], age_seconds=age,
                stale_after_seconds=STALE_AFTER_SECONDS, windows=windows)
