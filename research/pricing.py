"""Standard text prices in USD per million tokens. This snapshot is part of the
versioned research engine. Update the two Standard tables and verification date
together after checking https://developers.openai.com/api/docs/pricing.md.
Never use model-name prefixes, a subscription plan or a different service tier.
"""

SOURCE = "https://developers.openai.com/api/docs/pricing"
CHECKED_ON = "2026-12-26"
SHORT_LIMIT = 272_000


def _rates(input_price, output, read, long_input=None, long_output=None, long_read=None):
    prices = dict(input=input_price, output=output)
    if read is not None:
        prices["cached_input"] = read
    if long_input is not None:
        prices.update(long_threshold=SHORT_LIMIT, long_input=long_input, long_output=long_output)
        if long_read is not None:
            prices["long_cached_input"] = long_read
    return prices


# Columns for each tier are ordinary input, output and cache read. None means
# there is no published read discount. It must never become a zero price.
# The 30m and 12h write columns for these models are 1.25x and 2.5x input.
_WITH_WRITES = {
    "gpt-6.3-astra": _rates("8", "40", "0.40", "16", "60", "0.80"),
    "gpt-6.2-sol": _rates("2", "10", "0.10", "4", "15", "0.20"),
    "gpt-6.1-terra": _rates("1", "5", "0.05", "2", "7.50", "0.10"),
    "gpt-6-luna": _rates("0.10", "0.50", "0.01", "0.20", "0.75", "0.02"),
    "gpt-6.2-astra": _rates("8", "40", "0.40", "16", "60", "0.80"),
    "gpt-6-astra": _rates("10", "50", "1", "20", "75", "2"),
    "gpt-6.1-sol": _rates("2", "10", "0.10", "4", "15", "0.20"),
    "gpt-6-sol": _rates("2", "10", "0.20", "4", "15", "0.40"),
    "gpt-5.6-sol": _rates("5", "30", "0.50", "10", "45", "1"),
    "gpt-5.6-terra": _rates("2", "12", "0.20", "4", "18", "0.40"),
    "gpt-5.6-luna": _rates("0.20", "1.20", "0.02", "0.40", "1.80", "0.04"),
}

STANDARD_PRICES = {
    **_WITH_WRITES,
    "gpt-5.5": _rates("5", "30", "0.50", "10", "45", "1"),
    "gpt-5.5-pro": _rates("30", "180", None, "60", "270", None),
    "gpt-5.4": _rates("2.50", "15", "0.25", "5", "22.50", "0.50"),
    "gpt-5.4-pro": _rates("30", "180", None, "60", "270", None),
    # Single-rate models
    "gpt-5.4-mini": _rates("0.75", "4.50", "0.075"),
    "gpt-5.4-nano": _rates("0.20", "1.25", "0.02"),
    "gpt-5.2": _rates("1.75", "14", "0.175"),
    "gpt-5.2-pro": _rates("21", "168", None),
    "gpt-5.1": _rates("1.25", "10", "0.125"),
    "gpt-4.1": _rates("2", "8", "0.50"),
    "gpt-4.1-mini": _rates("0.40", "1.60", "0.10"),
    "gpt-4o": _rates("2.50", "10", "1.25"),
    "gpt-4o-mini": _rates("0.15", "0.60", "0.075"),
}

PRICING = dict(url=SOURCE, checked_on=CHECKED_ON, write_models=list(_WITH_WRITES))

