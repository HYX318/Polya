"""Deterministic price boundaries and reservations through the real research gateway."""

import json
import unittest
from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch

from polya.core.errors import Problem
from polya.core.schema import choice, obj
from polya.core.storage import encode
from polya.research import meter, pricing, report, settings

from tests.fixtures.research import OfflineCase

MODEL = "gpt-6.2-sol"
ASTRA = "gpt-6.3-astra"
RATES = pricing.STANDARD_PRICES[MODEL]
SCHEMA = obj(status=choice("ok"))


class Pricing(unittest.TestCase):
    def test_entire_request_uses_total_input_including_reads(self):
        # Paid output doesn't affect which tier applies. Cached tokens are not extra input.
        for inputs, tier, expected in [
            (271999, "short", "0.173998"),
            (272000, "short", "0.174"),
            (272001, "long", "0.343004"),
        ]:
            with self.subTest(inputs=inputs):
                self.assertEqual(meter.price_tier(RATES, inputs), tier)
                self.assertEqual(meter.cost(RATES, inputs, 1000, 200000), settings.nanodollars(expected))
        self.assertEqual(meter.cost(RATES, 272000, 0, 272000), 27200000)
        self.assertEqual(meter.cost(RATES, 272001, 0, 272001), 54400200)
        self.assertEqual(meter.cost(RATES, 272001, 0), 1088004000)
        self.assertEqual(meter.cost(RATES, 272000, 500000), 5544000000)

    def test_all_write_lifetimes_are_disjoint_from_reads_and_count_towards_threshold(self):
        # 1 ordinary input, 270k reads, 1k writes of each lifetime, 200 output.
        raw = dict(
            input_tokens=272001,
            cached_input_tokens=270000,
            cache_write_tokens=2000,
            cache_write_30m_tokens=1000,
            cache_write_12h_tokens=1000,
            output_tokens=200,
            reasoning_tokens=150,
        )
        usage, price = meter.metered(raw, RATES)
        self.assertEqual(price, 72004000)  # (4 + 54000 + 5000 + 10000 + 3000) × 1000
        self.assertEqual(usage["total_tokens"], 272201)
        self.assertEqual(meter.metered(dict(raw, input_tokens=272000), RATES)[1], 36500000)
        for override in [
            dict(cache_write_tokens=1999),
            dict(cache_write_tokens=True),
            dict(cached_input_tokens=270002),
            dict(cache_write_30m_tokens=-1),
            dict(total_tokens=272001),
            dict(cache_write_12h_tokens=0),
        ]:
            self.assertEqual(meter.metered(dict(raw, **override), RATES), (None, None))

    def test_absent_cache_price_never_uses_discount_from_another_tier(self):
        rates = dict(RATES)
        del rates["long_cached_input"]
        self.assertEqual(meter.cost(rates, 272001, 0, 272001), meter.cost(rates, 272001, 0))
        rates["long_cached_input"] = "0"
        self.assertEqual(meter.cost(rates, 272001, 0, 272001), 0)
        flat = dict(input="0.000000001", output="0.000000001")
        self.assertEqual(meter.price_tier(flat, 800000), "flat")
        self.assertEqual(meter.cost(flat, 1, 3, 1), 1)  # round up exactly once

    def test_reservation_covers_default_writes_full_output_and_all_reachable_tiers(self):
        self.assertEqual(meter.reservation(RATES, 272000, 1000), (690000000, "short"))
        self.assertEqual(meter.reservation(RATES, 272001, 1000), (1375005000, "long"))
        # A custom contract can have a lower long rate: the actual input may be
        # below the byte estimate and still incur the more expensive short rate.
        inverse = dict(RATES, long_input="1", long_output="1")
        self.assertEqual(meter.reservation(inverse, 272001, 1000), (690000000, "short"))

    def test_partial_or_invalid_tier_rejected_even_on_unselected_models(self):
        for changes in [
            dict(long_threshold=0),
            dict(long_threshold=272000.0),
            dict(long_threshold=True),
            dict(long_input="NaN"),
            dict(long_cached_input="4.1"),
            dict(long_output="0"),
            dict(long_cached_input="-0.1"),
            dict(long_output="1e-10"),
            dict(typo="2"),
        ]:
            with self.subTest(changes=changes), self.assertRaises(Problem):
                settings.checked_settings(
                    dict(settings.default_settings(), prices_per_million={MODEL: dict(RATES, **changes)})
                )
        for key in ("long_threshold", "long_input", "long_output"):
            rates = dict(RATES)
            del rates[key]
            with self.subTest(key=key), self.assertRaises(Problem):
                settings.checked_settings(dict(settings.default_settings(), prices_per_million={MODEL: rates}))


class LedgerCase(OfflineCase):
    def assert_breakdown(self, row, expected, subtotal, *, basis="snapshot", charged=None):
        details = row["cost_breakdown"]
        self.assertEqual((details["status"], details["basis"]), ("verified", basis))
        self.assertIsInstance(details["message"], str)
        items = {item["key"]: item for item in details["items"]}
        self.assertEqual(len(items), len(details["items"]))
        self.assertLessEqual(items.keys(), {"input", "cached_input", "cache_write_30m", "cache_write_12h", "output"})
        self.assertEqual({k for k, item in items.items() if item["tokens"]}, set(expected))
        for key, item in items.items():
            self.assertIs(type(item["tokens"]), int)
            self.assertIsInstance(item["usd"], str)
            if key not in expected:
                self.assertEqual(Decimal(item["usd"]), 0)
                continue
            tokens, rate = expected[key]
            self.assertEqual(item["tokens"], tokens)
            self.assertIsInstance(item["rate"], str)
            self.assertEqual(Decimal(item["rate"]), Decimal(rate))
            self.assertEqual(Decimal(item["usd"]), tokens * Decimal(rate) / 1_000_000)
        self.assertEqual(sum(Decimal(i["usd"]) for i in items.values()), Decimal(subtotal))
        self.assertEqual(Decimal(details["subtotal_usd"]), Decimal(subtotal))
        for key in ("recorded_usd", "calculated_usd"):
            self.assertIsInstance(details[key], str)
            self.assertEqual(Decimal(details[key]), Decimal(charged or subtotal))


class GatewayPricing(LedgerCase):
    def setUp(self):
        super().setUp()
        self.configure(model=MODEL, review_model=ASTRA, prices_per_million={}, max_output_tokens=1000)
        self.gateway = meter.Gateway(self.store, self.config, lambda: None)

    def request(self, estimated_input, *, subject="case", cap=None):
        # Choose ASCII prompt length to place the actual preflight estimator
        # either side of the production threshold, without any research inputs.
        model, effort = settings.model_for(self.config, "probe")
        framing = len(encode(["", SCHEMA, model, "probe", effort]).encode()) + 1024
        return self.gateway.call(1, "probe", subject, "a" * (estimated_input - framing), SCHEMA, per_request=cap)

    def response(self, n, reads=0, writes=0, status="completed", *, extended=0, role="probe"):
        details = dict(
            cached_tokens=reads,
            cache_write_tokens=writes + extended,
            cache_write_tokens_details=dict(ttl_30m_tokens=writes, ttl_12h_tokens=extended),
        )
        usage = dict(
            input_tokens=n,
            output_tokens=1000,
            total_tokens=n + 1000,
            input_tokens_details=details,
            output_tokens_details=dict(reasoning_tokens=900),
        )
        item = dict(type="message", role="assistant", content=[dict(type="output_text", text='{"status":"ok"}')])
        self.queue.setdefault(role, []).append((200, dict(usage=usage, status=status, output=[item])))
        return details

    def assert_standard_quote(self, row):
        self.assertEqual(row["price_source"], "standard")
        self.assertEqual(row["price_url"], pricing.PRICING["url"])
        self.assertEqual(row["price_checked_on"], pricing.PRICING["checked_on"])

    def assert_rates_with_writes(self, actual, original):
        expected = {k: Decimal(str(v)) for k, v in original.items()}
        for prefix in ("", "long_"):
            expected[prefix + "cache_write_30m"] = expected[prefix + "input"] * Decimal("1.25")
            expected[prefix + "cache_write_12h"] = expected[prefix + "input"] * Decimal("2.5")
        self.assertEqual({k: Decimal(str(v)) for k, v in actual.items()}, expected)

    def test_writer_and_referee_use_distinct_automatic_rates_without_editing_config(self):
        before = deepcopy(self.config)
        saved = (self.home / "config.json").read_bytes()
        for role in ("write", "referee"):
            self.response(1000, reads=300, writes=200, extended=100, role=role)
            self.gateway.call(1, role, "same-subject", "{}", SCHEMA)
        rows = report.calls(self.store)
        self.assertEqual([r["model"] for r in rows], [MODEL, ASTRA])
        self.assertEqual([r["cost_nano"] for r in rows], [11830000, 47320000])
        for row in rows:
            self.assert_standard_quote(row)
            self.assert_rates_with_writes(row["rates"], pricing.STANDARD_PRICES[row["model"]])
        self.assertEqual(self.config, before)
        self.assertEqual((self.home / "config.json").read_bytes(), saved)

    def test_automatic_prices_cannot_grant_a_budget(self):
        self.configure(model=ASTRA, budget=settings.default_settings()["budget"])
        before = deepcopy(self.config)
        with self.assertRaisesRegex(Problem, "累计"):
            self.request(2000)
        self.post.assert_not_called()
        self.assertFalse(report.calls(self.store))
        self.assertEqual(self.config, before)

    def test_standard_quotes_are_valid_independent_copies(self):
        settings.checked_settings(dict(self.config, prices_per_million=deepcopy(pricing.STANDARD_PRICES)))
        for model, reference in pricing.STANDARD_PRICES.items():
            with self.subTest(model=model):
                quote, source = settings.effective_price(self.config, model)
                self.assertEqual(source, "standard")
                self.assertEqual(quote, reference)
                self.assertIsNot(quote, reference)
                self.assertFalse(settings.price_issue(model, quote))
        self.assertEqual(self.config["prices_per_million"], {})
        self.post.assert_not_called()

    def test_flat_model_without_write_fees_does_not_overreserve(self):
        self.configure(model="gpt-4o-mini")
        self.response(2000, reads=1000)
        self.request(2000, cap=dict(max_usd="0.0009"))
        row = report.calls(self.store)[0]
        self.assert_standard_quote(row)
        self.assertEqual((row["reserved_price_tier"], row["price_tier"]), ("flat", "flat"))
        self.assertEqual((row["reserved_nano"], row["cost_nano"]), (900000, 825000))
        self.assert_breakdown(
            row, dict(input=(1000, "0.15"), cached_input=(1000, "0.075"), output=(1000, "0.60")), "0.000825"
        )

    def test_matching_partial_quotes_fill_only_at_dispatch(self):
        cases = [
            (MODEL, dict(input=2, output="10.00")),
            (ASTRA, dict(input="8.0", output=40, cached_input="0.4")),
            (ASTRA, dict(input="8", output=40, long_threshold=272000, long_input=16, long_output=60)),
        ]
        for index, (model, rates) in enumerate(cases):
            with self.subTest(model=model, rates=rates):
                self.configure(model=model, prices_per_million={model: rates})
                before = deepcopy(self.config)
                self.response(1000, reads=1000)
                self.request(2000, subject=str(index))
                row = report.calls(self.store)[-1]
                self.assert_standard_quote(row)
                self.assert_rates_with_writes(row["rates"], pricing.STANDARD_PRICES[model])
                self.assertEqual(row["cost_nano"], 10100000 if model == MODEL else 40400000)
                self.assertEqual(self.config, before)
                self.assertEqual(self.store.config(), before)

    def test_complete_custom_quote_wins_over_standard(self):
        custom = dict(
            input="3",
            output="8",
            cached_input="0.2",
            long_threshold=272000,
            long_input="6",
            long_output="13",
            long_cached_input="0.25",
        )
        self.configure(model=ASTRA, prices_per_million={ASTRA: custom})
        before = deepcopy(self.config)
        self.response(272001, reads=270000, writes=1000, extended=1000)
        self.request(272001)
        row = report.calls(self.store)[0]
        self.assertEqual(row["price_source"], "custom")
        self.assertIsNone(row["price_url"])
        self.assertIsNone(row["price_checked_on"])
        self.assert_rates_with_writes(row["rates"], before["prices_per_million"][ASTRA])
        self.assertEqual(row["reserved_nano"], 2053007500)
        self.assertEqual(row["cost_nano"], 103006000)
        self.assertEqual(self.config, before)

    def test_unknown_ids_conflicting_flat_prices_and_wrong_thresholds_never_spend(self):
        cases = [
            (ASTRA + "-snapshot", {}),
            ("ft:" + MODEL, {}),
            (ASTRA.upper(), {}),
            (MODEL, dict(input=1, output=10)),
            (ASTRA, dict(input=8, output=41)),
            (ASTRA, dict(input=8, output=40, cached_input="0.41")),
            (MODEL, dict(RATES, long_threshold=300000)),
        ]
        for model, rates in cases:
            self.configure(model=model, prices_per_million={model: rates} if rates else {})
            before = deepcopy(self.config)
            with self.subTest(model=model, rates=rates), self.assertRaisesRegex(Problem, "prices_per_million"):
                self.request(2000)
            self.assertEqual(self.config, before)
        self.post.assert_not_called()
        self.assertEqual(report.calls(self.store), [])

    def test_astra_threshold_reservation_settlement_and_historical_quotes(self):
        self.configure(model=ASTRA, budget=dict(self.config["budget"], max_usd="6"))
        before = deepcopy(self.config)
        # The first long input token reprices the entire request, including
        # cached reads, both write lifetimes, and the 1,000 output tokens.
        for n, cap in [(272000, "2.759999999"), (272001, "5.500019999")]:
            with self.assertRaisesRegex(Problem, "单次"):
                self.request(n, cap=dict(max_usd=cap))
        self.post.assert_not_called()
        self.assertFalse(report.calls(self.store))
        for n, cap in [(272000, "2.76"), (272001, "5.50002")]:
            self.response(n, reads=270000, writes=1000, extended=1000)
            self.request(n, subject=str(n), cap=dict(max_usd=cap))
        rows = report.calls(self.store)
        for row in rows:
            self.assert_standard_quote(row)
            saved = self.store.db.execute("SELECT rates FROM calls WHERE id=?", (row["id"],)).fetchone()
            stored = json.loads(saved["rates"])
            self.assertEqual(stored.pop("_quote")["version"], 2)
            self.assert_rates_with_writes(stored, pricing.STANDARD_PRICES[ASTRA])
        self.assert_breakdown(
            rows[0],
            dict(
                cached_input=(270000, "0.4"),
                cache_write_30m=(1000, "10"),
                cache_write_12h=(1000, "20"),
                output=(1000, "40"),
            ),
            "0.178",
        )
        self.assert_breakdown(
            rows[1],
            dict(
                input=(1, "16"),
                cached_input=(270000, "0.8"),
                cache_write_30m=(1000, "20"),
                cache_write_12h=(1000, "40"),
                output=(1000, "60"),
            ),
            "0.336016",
        )
        self.assertEqual([r["reserved_price_tier"] for r in rows], ["short", "long"])
        self.assertEqual([r["reserved_nano"] for r in rows], [2760000000, 5500020000])
        self.assertEqual([r["price_tier"] for r in rows], ["short", "long"])
        self.assertEqual([r["cost_nano"] for r in rows], [178000000, 336016000])
        total = meter.summary(self.store)
        self.assertEqual(total["estimated_usd"], "0.514016")
        self.assertEqual(total["reserved_usd"], "0")
        self.assertEqual(self.config, before)
        replacement = dict(pricing.STANDARD_PRICES[ASTRA], long_threshold=300000, long_input="100", long_output="500")
        with (
            patch.dict(pricing.STANDARD_PRICES, {ASTRA: replacement}),
            patch("polya.research.charges.WRITE_FACTORS", (Decimal("3"), Decimal("4"))),
            patch.dict(pricing.PRICING, url="https://example.invalid/updated", checked_on="2099-01-01"),
        ):
            self.request(272001, subject="272001")
            self.assertEqual(report.calls(self.store), rows)
            self.assertEqual(meter.summary(self.store), total)
        self.assertEqual(self.post.call_count, 2)

    def test_versioned_writes_use_stored_rates_and_never_fall_back_to_legacy_formula(self):
        self.response(1000, writes=100)
        self.request(2000)
        db = self.store.db
        stored = json.loads(db.execute("SELECT rates FROM calls").fetchone()["rates"])
        # Simulate a snapshot from a period with a different write price.
        stored["cache_write_30m"] = "2.75"
        with db:
            db.execute("UPDATE calls SET rates=?,cost_nano=12075000", (encode(stored),))
        self.assert_breakdown(
            report.calls(self.store)[0],
            dict(input=(900, "2"), cache_write_30m=(100, "2.75"), output=(1000, "10")),
            "0.012075",
        )
        del stored["cache_write_30m"]
        with db:
            db.execute("UPDATE calls SET rates=?", (encode(stored),))
        details = report.calls(self.store)[0]["cost_breakdown"]
        self.assertEqual(details["status"], "unavailable")
        self.assertEqual(Decimal(details["recorded_usd"]), Decimal("0.012075"))
        self.assertIsNone(details["calculated_usd"])

    def test_rounding_only_after_adding_all_precise_line_items(self):
        unit = "0.000000001"
        rates = dict(input=unit, output=unit, cached_input=unit)
        self.configure(model="synthetic", prices_per_million={"synthetic": rates})
        self.response(4, reads=1, writes=1, extended=1)
        self.request(2000)
        row = report.calls(self.store)[0]
        self.assertEqual(row["cost_nano"], 1)
        self.assert_breakdown(
            row,
            dict(
                input=(1, unit),
                cached_input=(1, unit),
                cache_write_30m=(1, "0.00000000125"),
                cache_write_12h=(1, "0.0000000025"),
                output=(1000, unit),
            ),
            "0.00000000000100575",
            charged="0.000000001",
        )

    def test_global_stage_and_one_request_caps_enforced_before_dispatch(self):
        below = dict(max_usd="1.375004999")  # one nanodollar below required
        self.config["budget"].update(below)
        with self.assertRaisesRegex(Problem, "累计"):
            self.request(272001)
        self.config["budget"]["max_usd"] = "1.375005"
        self.config["stage_budgets"]["probe"] = below
        with self.assertRaisesRegex(Problem, "probe"):
            self.request(272001)
        self.config["stage_budgets"].clear()
        with self.assertRaisesRegex(Problem, "单次"):
            self.request(272001, cap=below)
        self.post.assert_not_called()
        self.assertFalse(report.calls(self.store))
        self.response(272001, writes=272001)
        self.request(272001, cap=dict(max_usd="1.375005"))
        total = meter.summary(self.store)
        self.assertEqual(total["estimated_usd"], "1.375005")
        self.assertEqual(total["reserved_usd"], "0")
        self.assertEqual(total["by_role"]["probe"]["cache_write_tokens"], 272001)

    def test_long_reservation_short_settlement_and_independent_requests(self):
        self.response(272000, reads=200000)
        self.response(272001, reads=200000)
        self.request(280000, subject="short")
        self.request(280000, subject="long")
        rows = report.calls(self.store)
        self.assertEqual([r["reserved_price_tier"] for r in rows], ["long", "long"])
        self.assertEqual([r["price_tier"] for r in rows], ["short", "long"])
        self.assertEqual([r["cost_nano"] for r in rows], [174000000, 343004000])
        self.assertEqual(meter.summary(self.store)["estimated_usd"], "0.517004")
        self.assertEqual(meter.summary(self.store)["total_tokens"], 546001)
        self.config["prices_per_million"][MODEL] = dict(RATES, long_output="900")
        self.request(280000, subject="long")  # exact checkpoint reuse retains the original snapshot
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(rows, report.calls(self.store))

    def test_missing_or_invalid_breakdown_keeps_long_reservation_across_next_request(self):
        self.response(272001, reads=200000, writes=1).pop("cache_write_tokens_details")
        with self.assertRaisesRegex(Problem, "预留"):
            self.request(272001)
        row = report.calls(self.store)[0]
        self.assert_standard_quote(row)
        self.assertEqual(row["reserved_price_tier"], "long")
        self.assertIsNone(row["price_tier"])
        details = row["cost_breakdown"]
        self.assertEqual(details["status"], "pending")
        self.assertEqual(details["items"], [])
        for key in ("recorded_usd", "calculated_usd", "subtotal_usd"):
            self.assertIsNone(details[key])
        self.assertEqual(meter.summary(self.store)["reserved_usd"], "1.375005")
        self.config["budget"]["max_usd"] = "2"
        with self.assertRaisesRegex(Problem, "累计"):
            self.request(272000, subject="denied")
        self.post.assert_called_once()

    def test_missing_write_total_is_not_an_explicit_zero_for_write_priced_model(self):
        data = self.response(2000, reads=100)
        del data["cache_write_tokens_details"], data["cache_write_tokens"]
        with self.assertRaisesRegex(Problem, "预留"):
            self.request(2000)
        (first,) = report.calls(self.store)
        self.assertEqual(first["cost_breakdown"]["status"], "pending")
        self.assertEqual(meter.summary(self.store)["reserved_usd"], "0.015")
        self.response(2000, reads=100).pop("cache_write_tokens_details")
        self.request(2000, subject="explicit zero")
        second = report.calls(self.store)[1]
        self.assertEqual(second["cost_breakdown"]["status"], "verified")
        self.assertEqual(second["usage"]["cache_write_tokens"], 0)

    def test_partial_response_still_charges_real_usage_at_long_rate(self):
        self.response(272001, reads=200000, writes=20000, status="incomplete")
        with self.assertRaises(Problem):
            self.request(272001)
        row = report.calls(self.store)[0]
        self.assertEqual(row["price_tier"], "long")
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["cost_nano"], 363004000)
        self.assertEqual(meter.summary(self.store)["reserved_usd"], "0")

    def test_real_usage_crossing_estimated_threshold_records_charge_and_pauses(self):
        self.response(272001)
        with self.assertRaisesRegex(Problem, "实际用量"):
            self.request(272000)
        self.assertEqual(self.post.call_count, 1)
        row = report.calls(self.store)[0]
        self.assertEqual((row["status"], row["reserved_price_tier"], row["price_tier"]), ("failed", "short", "long"))
        self.assertEqual(row["cost_nano"], 1103004000)


class HistoricalPricing(LedgerCase):
    def insert_legacy(self, *, cost_nano=374774000, writes=True):
        # Synthetic R11 ledger shape. Do not derive old prices or usage from
        # today's catalog, gateway or a user's workspace.
        rates = dict(
            input="8",
            cached_input="0.40",
            output="40",
            long_threshold=272000,
            long_input="16",
            long_cached_input="0.80",
            long_output="60",
            _quote=dict(
                price_source="standard",
                reserved_price_tier="short",
                price_url="https://example.invalid/prices",
                price_checked_on="2026-12-26",
            ),
        )
        usage = dict(
            input_tokens=12118, cached_input_tokens=0, output_tokens=6340, reasoning_tokens=40, total_tokens=18458
        )
        if writes:
            usage.update(cache_write_tokens=12115, cache_write_30m_tokens=12115, cache_write_12h_tokens=0)
        with self.store.db as db:
            db.execute(
                "INSERT INTO calls (revision,role,model,status,max_output_tokens,reserved_tokens,"
                "reserved_nano,rates,usage,cost_nano) VALUES(10,'probe',?,'ok',100000,141166,4411660000,?,?,?)",
                (ASTRA, encode(rates), encode(usage), cost_nano),
            )

    def read_only_row(self):
        db = self.store.db
        changes = db.total_changes
        (row,) = report.calls(self.store)
        self.assertEqual(db.total_changes, changes)
        self.post.assert_not_called()
        return row

    def test_r11_breakdown_uses_historical_formula_without_upgrading_the_row(self):
        self.insert_legacy()
        with (
            patch.dict(pricing.STANDARD_PRICES, {ASTRA: dict(input="1", output="1")}),
            patch("polya.research.charges.WRITE_FACTORS", (Decimal("3"), Decimal("4"))),
            patch.dict(pricing.PRICING, write_models=[]),
        ):
            row = self.read_only_row()
        self.assertEqual(row["price_tier"], "short")
        self.assertIsNone(row["price_snapshot_version"])
        self.assertEqual(
            set(row["cost_breakdown"]["derived_rates"]),
            {"cache_write_30m", "cache_write_12h", "long_cache_write_30m", "long_cache_write_12h"},
        )
        self.assert_breakdown(
            row, dict(input=(3, "8"), cache_write_30m=(12115, "10"), output=(6340, "40")), "0.374774", basis="legacy"
        )
        self.assertEqual(self.read_only_row(), row)

    def test_missing_reservation_metadata_does_not_invoke_current_budget_policy(self):
        self.insert_legacy()
        db = self.store.db
        rates = json.loads(db.execute("SELECT rates FROM calls").fetchone()[0])
        del rates["_quote"]
        with db:
            db.execute("UPDATE calls SET rates=?,reserved_tokens=500000", (encode(rates),))
        with patch("polya.research.meter.reservation", side_effect=AssertionError("must not re-price")):
            row = self.read_only_row()
        self.assertIsNone(row["reserved_price_tier"])
        self.assertEqual(row["price_tier"], "short")
        self.assertEqual(row["cost_breakdown"]["calculated_usd"], "0.374774")

    def test_unreadable_or_torn_quotes_do_not_hide_the_original_amount(self):
        self.insert_legacy()
        db = self.store.db
        rates = json.loads(db.execute("SELECT rates FROM calls").fetchone()[0])
        broken = dict(rates)
        del broken["long_threshold"]
        for raw in [
            "{",
            "[]",
            encode(dict(rates, _quote=None)),
            encode(dict(rates, _quote="corrupt")),
            encode(dict(rates, _quote={"version": 99})),
            encode(broken),
            encode(dict(rates, long_threshold=0)),
        ]:
            with self.subTest(raw=raw), db:
                db.execute("UPDATE calls SET rates=?,reserved_nano=NULL", (raw,))
                row = self.read_only_row()
                self.assertEqual(row["cost_breakdown"]["status"], "unavailable")
                self.assertEqual(row["cost_breakdown"]["recorded_usd"], "0.374774")
                self.assertIsNone(row["reserved_usd"])

    def test_legacy_flat_quote_does_not_invent_a_write_price_for_an_unpriced_model(self):
        self.insert_legacy()
        counts = dict(
            input_tokens=1,
            cached_input_tokens=0,
            output_tokens=1,
            total_tokens=2,
            cache_write_tokens=0,
            cache_write_30m_tokens=0,
            cache_write_12h_tokens=0,
        )
        rates = dict(input="0.15", cached_input="0.075", output="0.60")
        with self.store.db as db:
            db.execute(
                "UPDATE calls SET model='gpt-4o-mini',rates=?,usage=?,cost_nano=750", (encode(rates), encode(counts))
            )
        row = self.read_only_row()
        self.assertEqual(row["cost_breakdown"]["status"], "verified")
        self.assertIsNone(row["rates"]["cache_write_30m"])
        self.assertIsNone(row["rates"]["cache_write_12h"])

    def test_difference_of_one_nanodollar_is_reported_without_changing_ledger_totals(self):
        self.insert_legacy(cost_nano=374774001)
        row = self.read_only_row()
        details = row["cost_breakdown"]
        self.assertEqual(details["status"], "mismatch")
        self.assertTrue(details["message"])
        self.assertEqual(Decimal(details["recorded_usd"]), Decimal("0.374774001"))
        self.assertEqual(Decimal(details["calculated_usd"]), Decimal("0.374774"))
        self.assertEqual(Decimal(details["subtotal_usd"]), Decimal("0.374774"))
        self.assertEqual(row["cost_nano"], 374774001)
        self.assertEqual(Decimal(meter.summary(self.store)["estimated_usd"]), Decimal("0.374774001"))

    def test_missing_historical_write_counts_are_not_guessed_from_the_recorded_cost(self):
        self.insert_legacy(writes=False)
        details = self.read_only_row()["cost_breakdown"]
        self.assertEqual(details["status"], "unavailable")
        self.assertTrue(details["message"])
        self.assertEqual(details["items"], [])
        self.assertIsNone(details["calculated_usd"])
        self.assertIsNone(details["subtotal_usd"])
        self.assertEqual(Decimal(details["recorded_usd"]), Decimal("0.374774"))
