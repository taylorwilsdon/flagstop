"""Estimate what requests would cost at API list prices, from a local snapshot."""
from __future__ import annotations

import json
import re
from pathlib import Path

# USD per million tokens, from LiteLLM's model price list (the source ccusage uses).
PRICES = json.loads(Path(__file__).with_name("prices.json").read_bytes())
# Release dates and Antigravity's effort levels do not change the price.
VARIANT = re.compile(r" \(.*\)$|-\d{8}$|-\d{4}-\d{2}-\d{2}$|-tiered-[a-z]+$")


def breakdown(model, counts):
    """Return itemized API list cost breakdown in USD, or None for an unpriced model."""
    rates = PRICES.get(VARIANT.sub("", model).lower().replace(" ", "-"))
    if not rates:
        return None
    long_context = "long" in rates and counts["input"] > rates["long"]["over"]
    if long_context:
        rates = rates["long"]
    cached, written, hour = counts["cached"], counts["written"], counts.get("written_1h", 0)
    fresh = max(0, counts["input"] - cached - written)
    # Providers without a separate cache write price bill writes as input.
    write = rates.get("write", rates["input"])
    cost_input = fresh * rates["input"] / 1e6
    cost_cached = cached * rates["cached"] / 1e6
    cost_written = ((written - hour) * write + hour * rates.get("write_1h", write)) / 1e6
    cost_output = counts["output"] * rates["output"] / 1e6
    total = cost_input + cost_cached + cost_written + cost_output
    no_cache = (counts["input"] * rates["input"] + counts["output"] * rates["output"]) / 1e6
    return dict(
        cost=total,
        cost_input=cost_input,
        cost_cached=cost_cached,
        cost_written=cost_written,
        cost_output=cost_output,
        cost_no_cache=no_cache,
        long_context=1 if long_context else 0,
    )


def cost(model, counts):
    """Return a request's estimated cost in USD, or None for a model without a price."""
    info = breakdown(model, counts)
    return None if info is None else info["cost"]
