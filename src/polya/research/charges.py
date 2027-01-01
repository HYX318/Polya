"""One exact calculation for reservations, settlement and read-only ledger audits.

Never resolve a model or import today's price list here. A call has its own
quote, including the write rates in both tiers as of snapshot version 2.
"""

from decimal import ROUND_CEILING, Decimal, DecimalException, localcontext

from polya.core.errors import Problem, must
from polya.research.settings import number, usd

VERSION = 2
# Old ledgers have no version field. Preserve their actual calculation even
# when the provider's write pricing or the defaults for new requests change.
_LEGACY_WRITES = (Decimal("1.25"), Decimal("2.5"))
# The unversioned engine did not snapshot which models had write prices.
# Keep its December 2026 coverage separate from the changing live catalog.
_LEGACY_WRITE_MODELS = frozenset(
    {
        "gpt-6.3-astra",
        "gpt-6.2-sol",
        "gpt-6.1-terra",
        "gpt-6-luna",
        "gpt-6.2-astra",
        "gpt-6-astra",
        "gpt-6.1-sol",
        "gpt-6-sol",
        "gpt-5.6-sol",
        "gpt-5.6-terra",
        "gpt-5.6-luna",
    }
)
WRITE_FACTORS = _LEGACY_WRITES
WRITE_KEYS = ("cache_write_30m", "cache_write_12h")
RATE_KEYS = ("input", "cached_input", *WRITE_KEYS, "output")
USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "cache_write_30m_tokens",
    "cache_write_12h_tokens",
)


def decimal_text(n):
    """Fixed-point text for JSON and the UI, without rounding individual lines."""
    text = format(n, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def price_tier(rates, inputs):
    if "long_threshold" not in rates:
        must(not any(k.startswith("long_") for k in rates), "分档单价缺少阈值。")
        return "flat"
    must(type(rates["long_threshold"]) is int and rates["long_threshold"] > 0, "分档阈值无效。")
    return "long" if inputs > rates["long_threshold"] else "short"


def snapshot(rates, *, writes=True, legacy=False):
    result = dict(rates)
    factors = _LEGACY_WRITES if legacy else WRITE_FACTORS
    for prefix in ("", "long_") if "long_threshold" in rates else ("",):
        price = number(rates[prefix + "input"])
        result.setdefault(prefix + "cached_input", rates[prefix + "input"])
        for key, factor in zip(WRITE_KEYS, factors):
            result.setdefault(prefix + key, decimal_text(price * factor) if writes else None)
    return result


def _write_price(value):
    if value is None:
        return None
    # Config permits 9 decimal places. The derived write rate can have 11.
    price = Decimal(str(value))
    must(price.is_finite() and 0 <= price <= 25 * 10**8 and -11 <= price.as_tuple().exponent <= 10, "写入单价无效。")
    return price


def calculate(rates, inputs, outputs, cached=0, *, write_30m=0, write_12h=0):
    """Return rounded nanodollars, exact USD subtotal and five disjoint charges."""
    prefix = "long_" if price_tier(rates, inputs) == "long" else ""
    ordinary = inputs - cached - write_30m - write_12h
    counts = (ordinary, cached, write_30m, write_12h, outputs)
    must(min(counts) >= 0, "缓存读写数量与输入总量不符。")
    items = []
    with localcontext() as ctx:
        ctx.prec = 44
        subtotal = Decimal(0)
        for key, tokens in zip(RATE_KEYS, counts):
            raw = rates[prefix + key]
            rate = _write_price(raw) if key in WRITE_KEYS else number(raw)
            must(rate is not None or not tokens, "有缓存写入用量，缺少对应写入单价。")
            amount = tokens * rate / 1_000_000 if tokens else Decimal(0)
            subtotal += amount
            items.append(
                dict(
                    key=key,
                    tokens=tokens,
                    rate=decimal_text(rate) if rate is not None else None,
                    usd=decimal_text(amount),
                )
            )
        nano = int((subtotal * 10**9).to_integral_value(rounding=ROUND_CEILING))
    return nano, decimal_text(subtotal), items


def cost(rates, inputs, outputs, cached=0, *, write_30m=0, write_12h=0):
    """Accept raw configuration for estimates, and fixed quotes for live calls."""
    if "cache_write_30m" not in rates:
        rates = snapshot(rates)
    return calculate(rates, inputs, outputs, cached, write_30m=write_30m, write_12h=write_12h)[0]


def normalized_usage(data):
    if not isinstance(data, dict):
        return None
    values = {key: data.get(key, 0) for key in (*USAGE_FIELDS, "total_tokens", "reasoning_tokens")}
    if (
        not all(type(n) is int and 0 <= n <= 10**9 for n in values.values())
        or not {"input_tokens", "output_tokens"} <= data.keys()
        or values["cache_write_30m_tokens"] + values["cache_write_12h_tokens"] != values["cache_write_tokens"]
        or values["cached_input_tokens"] + values["cache_write_tokens"] > values["input_tokens"]
        or values["reasoning_tokens"] > values["output_tokens"]
    ):
        return None
    total = values["input_tokens"] + values["output_tokens"]
    if total <= 0 or data.get("total_tokens", total) != total:
        return None
    values["total_tokens"] = total
    return values


def metered(data, rates, *, require_writes=False):
    values = normalized_usage(data)
    if values is None:
        return None, None
    # The adapter preserves an explicit zero and derives the total if both
    # lifetimes were reported. An omitted count is not evidence of zero writes.
    if require_writes and "cache_write_tokens" not in data and values["input_tokens"] > values["cached_input_tokens"]:
        return None, None
    return values, cost(
        rates,
        values["input_tokens"],
        values["output_tokens"],
        values["cached_input_tokens"],
        write_30m=values["cache_write_30m_tokens"],
        write_12h=values["cache_write_12h_tokens"],
    )


def audit(rates, version, usage, recorded_nano, model):
    """Explain a historical estimate without updating the ledger or its totals."""
    basis = "snapshot" if version == VERSION else "legacy" if version is None else "unknown"
    details = dict(
        status="unavailable",
        basis=basis,
        items=[],
        subtotal_usd=None,
        calculated_usd=None,
        recorded_usd=usd(recorded_nano) if recorded_nano is not None else None,
        message="历史用量或单价记录不完整，无法可靠复算。",
    )
    if recorded_nano is None:
        details.update(status="pending", message="用量未确认，预留金额仍计入预算。")
        return rates, details
    counts = normalized_usage(usage)
    # Older versions did not record cache writes. The ledger total cannot
    # establish that these tokens were ordinary inputs or establish a TTL.
    if counts is None or not set(USAGE_FIELDS) <= usage.keys() or basis == "unknown":
        return rates, details
    try:
        if basis == "legacy":
            writes = bool(counts["cache_write_tokens"]) or model in _LEGACY_WRITE_MODELS
            original = rates
            rates = snapshot(rates, writes=writes, legacy=True)
            details["derived_rates"] = sorted(k for k in rates.keys() - original.keys() if rates[k] is not None)
        # A missing threshold must not silently turn a two-tier quote into a
        # flat rate. Neither tier of a versioned snapshot may need today's data.
        for prefix in ("", "long_") if "long_threshold" in rates else ("",):
            if not all(prefix + key in rates for key in RATE_KEYS):
                return rates, details
        nano, subtotal, items = calculate(
            rates,
            counts["input_tokens"],
            counts["output_tokens"],
            counts["cached_input_tokens"],
            write_30m=counts["cache_write_30m_tokens"],
            write_12h=counts["cache_write_12h_tokens"],
        )
    except (Problem, KeyError, TypeError, ValueError, DecimalException):
        return rates, details
    matches = nano == recorded_nano
    details.update(
        status="verified" if matches else "mismatch",
        items=items,
        subtotal_usd=subtotal,
        calculated_usd=usd(nano),
        message="复算与原记录一致。" if matches else "复算与原记录不一致。账本和预算保留原金额，请核对调用记录。",
    )
    return rates, details
