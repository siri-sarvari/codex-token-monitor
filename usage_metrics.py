"""Small summaries of recorded calls and canonical compaction events."""
def metrics(calls=0, sampled_calls=0, input_tokens=0, compactions=0, complete=True):
    return dict(model_calls=calls, sampled_calls=sampled_calls, call_input_tokens=input_tokens,
                average_input_tokens=input_tokens / sampled_calls if sampled_calls else None,
                compactions=compactions, calls_complete=complete)


def combine(items):
    items = list(items)
    return metrics(sum(x['model_calls'] for x in items), sum(x['sampled_calls'] for x in items),
                   sum(x['call_input_tokens'] for x in items), sum(x['compactions'] for x in items),
                   all(x['calls_complete'] for x in items))
