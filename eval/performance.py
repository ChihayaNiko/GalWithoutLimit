"""Usage is reported only where known. Prices are per million tokens."""

import math
from statistics import median


def validate_price(price):
    if (
        not isinstance(price, dict)
        or not isinstance(price.get("currency"), str)
        or not price["currency"].strip()
    ):
        raise ValueError("currency required")
    for k in ("input", "cached", "output"):
        if (
            type(price.get(k)) not in (int, float)
            or not math.isfinite(price[k])
            or price[k] < 0
        ):
            raise ValueError("invalid price: " + k)
    return price


def statistics(spans, price):
    times = sorted(s["ms"] for s in spans)
    requests = sum(s["http"] for s in spans)
    usage = [u for s in spans for u in s["usage"]]
    complete = bool(requests) and all(s["http"] == len(s["usage"]) for s in spans)
    cost = 0
    for u in usage:
        i, o, h = (
            u.get("prompt_tokens"),
            u.get("completion_tokens"),
            u.get("prompt_cache_hit_tokens"),
        )
        if price and price["input"] == price["cached"] and h is None:
            h = 0
        if any(type(x) is not int or x < 0 for x in (i, o, h)) or h > i:
            complete = False
        elif price:
            cost += (
                (i - h) * price["input"] + h * price["cached"] + o * price["output"]
            ) / 1e6
    return dict(
        calls=len(times),
        http=requests,
        errors=sum(s["status"] != "ok" for s in spans),
        retries=sum(max(0, s["http"] - 1) for s in spans),
        p50_ms=median(times) if times else None,
        p95_ms=times[math.ceil(len(times) * 0.95) - 1] if times else None,
        usage_records=len(usage),
        cost=cost if price and complete else None,
        input_tokens=sum(u.get("prompt_tokens", 0) for u in usage) if usage else None,
        output_tokens=sum(u.get("completion_tokens", 0) for u in usage)
        if usage
        else None,
    )


def performance(rows, price):
    if price:
        validate_price(price)
    spans = [s for r in rows for s in r["spans"]]
    generation = statistics([s for s in spans if s["role"] != "judge"], price)
    count = sum(len(r.get("completed_turn_ms", [])) for r in rows)
    return dict(
        **statistics(spans, price),
        rates=price,
        generation=generation,
        generation_cost_per_completed_turn=generation["cost"] / count
        if count and generation["cost"] is not None
        else None,
        by_role={
            role: statistics([s for s in spans if s["role"] == role], price)
            for role in sorted({s["role"] for s in spans})
        },
    )
