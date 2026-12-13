"""Score manually matched priority concepts using original media time in ms."""
def assess(events, tolerance_ms=500):
    errors = {}
    seen = set()
    for event in events:
        key = event["id"]
        # Ids must be unique across every event, silent ones included.
        if key in seen:
            raise ValueError("Duplicate concept id")
        seen.add(key)
        source, dubbed = event["source_ms"], event.get("dub_ms")
        if source is None:
            if dubbed is not None:
                raise ValueError("Unexpected speech assigned to silent event")
            continue
        # For fixed video the writing timestamp cancels in the offset difference.
        errors[key] = None if dubbed is None else dubbed - source
    if not errors:
        raise ValueError("No spoken concepts to evaluate")
    failed = [k for k, v in errors.items() if v is None or abs(v) > tolerance_ms]
    return {"errors_ms": errors, "failed": failed, "rate": 1 - len(failed)/len(errors)}
