from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from decimal import Decimal, ROUND_DOWN, localcontext
import math
from pathlib import Path
import unittest

from bondforge.model import InputError, Request, json_load
from bondforge.pricing import batch, quote, replay
from bondforge.schedule import schedule, year_fraction
from bondforge.server import EXAMPLES


D = Decimal


def fixture(name):
    return json_load((EXAMPLES / (name + ".json")).read_text(encoding="utf-8"))


def close(a, b, tolerance="0.00000002"):
    return abs(D(a) - D(b)) <= D(tolerance)


class PricingReferenceTests(unittest.TestCase):
    def test_microsoft_published_price(self):
        quote_result = quote(fixture("excel-price"))
        self.assertEqual(D(quote_result["price"]["cleanPer100"]).quantize(D(".01")), D("94.63"))

    def test_independent_geometric_sum_excel_price(self):
        # This derivation uses a geometric annuity and half-period discount.
        p = 1 + 0.065 / 2
        n = 20
        coupon_pv = 2.875 * (1 - p ** -n) / (p - 1) * math.sqrt(p)
        expected = coupon_pv + 100 * p ** (-(n - .5)) - 1.4375
        actual = quote(fixture("excel-price"))["price"]["cleanPer100"]
        self.assertAlmostEqual(float(actual), expected, places=7)

    def test_at_par_on_coupon_date(self):
        data = fixture("excel-price")
        data["market"]["asOf"] = "2007-11-15"
        data["pricing"]["yield"] = data["bond"]["couponRate"]
        result = quote(data)
        self.assertEqual(result["price"]["cleanPer100"], "100.00000000")
        self.assertEqual(result["price"]["accruedAmount"], "0.00000000")

    def test_negative_zero_rate_closed_form(self):
        row = quote(fixture("zero"))
        settle = date.fromisoformat(row["settlementDate"])
        pay = date.fromisoformat(row["cashFlows"][-1]["paymentDate"])
        expected = 100 * math.exp(.004 * (pay - settle).days / 365)
        self.assertAlmostEqual(float(row["price"]["dirtyPer100"]), expected, places=7)
        self.assertLess(D(row["yieldToMaturity"]["annualRate"]), 0)

    def test_coupon_only_before_zero_par_redemption_has_no_effect(self):
        sample = deepcopy(fixture("zero"))
        sample["bond"]["exCouponDays"] = 10
        self.assertEqual(quote(sample)["price"], quote(fixture("zero"))["price"])

    def test_clean_dirty_identity(self):
        for name in ("long-first", "ex-coupon", "fixed", "zero", "excel-price"):
            with self.subTest(name=name):
                result = quote(fixture(name))["price"]
                self.assertTrue(close(D(result["cleanPer100"]) + D(result["accruedPer100"]), result["dirtyPer100"]))

    def test_pvs_reconcile_at_presentation_precision(self):
        row = quote(fixture("excel-price"))
        values = sum(D(c["pvPer100"]) for c in row["cashFlows"])
        tolerance = len(row["cashFlows"]) * D("0.000000005") + D("0.000000005")
        self.assertLessEqual(abs(values - D(row["price"]["dirtyPer100"])), tolerance)

    def test_cash_flow_ytm_inverts_dirty_price(self):
        for name in ("long-first", "ex-coupon", "fixed", "zero"):
            sample = fixture(name)
            result = quote(sample)
            sample["pricing"] = {"model": "YIELD", "yield": result["yieldToMaturity"]["annualRate"]}
            self.assertTrue(close(quote(sample)["price"]["dirtyPer100"], result["price"]["dirtyPer100"]))

    def test_ytm_on_extremely_small_pv_uses_relative_tolerance(self):
        data = fixture("zero")
        data["bond"].update(issueDate="2026-12-03", maturityDate="2086-12-03", frequency=12)
        data["market"]["zeroRates"] = [{"date": "2090-12-03", "rate": "1"}]
        data["pricing"].update(zSpreadBps="10000", shockBps=[0])
        result = quote(data)
        expected = 12 * math.expm1(2 / 12)
        self.assertAlmostEqual(float(result["yieldToMaturity"]["annualRate"]), expected, places=12)

    def test_impossible_yield_shock_preserves_valid_base_and_other_scenarios(self):
        data = fixture("excel-price")
        data["pricing"].update(yieldBasis="COUPON", shockBps=[-1000, 0, 100])
        data["pricing"]["yield"] = "-1.95"
        result = quote(data)
        self.assertEqual(result["price"], quote(data, full=False)["price"])
        self.assertEqual(result["scenarios"][0]["error"]["code"], "INVALID_SCENARIO_YIELD")
        self.assertIsNone(result["scenarios"][0]["cleanPer100"])
        self.assertEqual(result["scenarios"][1]["dirtyPer100"], result["price"]["dirtyPer100"])
        self.assertIsNotNone(result["risk"]["dv01Per100"])

    def test_yield_finite_difference_reports_unavailability_at_floor(self):
        data = fixture("excel-price")
        data["pricing"]["yield"] = "-1.99999999999999999999999"
        data["pricing"]["shockBps"] = [0]
        result = quote(data)
        self.assertEqual(result["yieldToMaturity"]["annualRate"], data["pricing"]["yield"])
        self.assertIsNone(result["risk"]["dv01Per100"])
        self.assertIn("compounding floor", result["risk"]["unavailableReason"])
        self.assertTrue(replay(result)["verified"])

    def test_parallel_shock_decreases_price_and_increases_demand(self):
        scenarios = quote(fixture("fixed"))["scenarios"]
        for before, after in zip(scenarios, scenarios[1:]):
            self.assertGreater(D(before["cleanPer100"]), D(after["cleanPer100"]))
            self.assertLess(D(before["hypotheticalQuantity"]), D(after["hypotheticalQuantity"]))

    def test_dv01_matches_separate_plus_and_minus_one_bp_quotes(self):
        request = fixture("fixed")
        original = quote(request)
        spread = D(request["pricing"]["zSpreadBps"])
        request["pricing"]["zSpreadBps"] = str(spread - 1)
        down = quote(request, full=False)["price"]["dirtyPer100"]
        request["pricing"]["zSpreadBps"] = str(spread + 1)
        up = quote(request, full=False)["price"]["dirtyPer100"]
        self.assertTrue(close((D(down) - D(up)) / 2, original["risk"]["dv01Per100"]))

    def test_key_rate_matches_independent_curve_rebuild(self):
        request = fixture("fixed")
        result = quote(request)
        for i, knot in enumerate(request["market"]["zeroRates"]):
            with self.subTest(i=i):
                rate = D(knot["rate"])
                knot["rate"] = str(rate - D(".0001"))
                down = quote(request, full=False)["price"]["dirtyPer100"]
                knot["rate"] = str(rate + D(".0001"))
                up = quote(request, full=False)["price"]["dirtyPer100"]
                knot["rate"] = str(rate)
                self.assertTrue(close((D(down) - D(up)) / 2, result["risk"]["keyRates"][i]["dv01Per100"]))

    def test_face_scaling_preserves_per_100_quote(self):
        data = fixture("fixed")
        base = quote(data, full=False)["price"]
        data["bond"]["face"] = "3000000"
        scaled = quote(data, full=False)["price"]
        self.assertEqual(base["cleanPer100"], scaled["cleanPer100"])
        self.assertTrue(close(D(base["cleanAmount"]) * 3, scaled["cleanAmount"]))

    def test_known_elasticity_and_extrapolation_flag(self):
        data = fixture("fixed")
        pairs = [(100, 10000), (200, 2500), (50, 40000), (250, 1600), (125, 6400)]
        data["pricing"]["demand"] = {"observations": [{"price": p, "quantity": q} for p, q in pairs]}
        result = quote(data)
        self.assertEqual(result["demand"]["method"], "LOG_LOG_OLS")
        self.assertEqual(result["demand"]["priceElasticity"], "-2.00000000")
        self.assertEqual(result["demand"]["fit"]["rSquared"], "1.00000000")
        self.assertFalse(result["demand"]["fit"]["outsideObservedRange"])
        data["bond"]["face"] = "100"
        data["pricing"]["zSpreadBps"] = "10000"
        self.assertTrue(quote(data)["demand"]["fit"]["outsideObservedRange"])

    def test_flat_quantity_fit_has_zero_elasticity_and_undefined_r_squared(self):
        data = fixture("fixed")
        data["pricing"]["demand"] = {"observations": [{"price": p, "quantity": 100} for p in range(97, 102)]}
        output = quote(data)["demand"]
        self.assertEqual(output["priceElasticity"], "0.00000000")
        self.assertIsNone(output["fit"]["rSquared"])
        self.assertEqual(output["hypotheticalQuantity"], "100.0000")

class ConventionTests(unittest.TestCase):
    def test_leap_act_act_isda(self):
        start, end = date(2023, 12, 31), date(2024, 3, 1)
        self.assertEqual(year_fraction(start, end, "ACT_ACT_ISDA"), D(1) / 365 + D(60) / 366)

    def test_act_360_and_365f(self):
        start, end = date(2024, 2, 28), date(2024, 3, 1)
        self.assertEqual(year_fraction(start, end, "ACT_360"), D(2) / 360)
        self.assertEqual(year_fraction(start, end, "ACT_365F"), D(2) / 365)

    def test_30e_isda_february_termination_exception(self):
        start, end = date(2027, 1, 31), date(2027, 2, 28)
        self.assertEqual(year_fraction(start, end, "30E_360_ISDA", maturity=end), D(28) / 360)
        self.assertEqual(year_fraction(start, end, "30E_360_ISDA"), D(30) / 360)
        self.assertEqual(year_fraction(start, end, "30E_360"), D(28) / 360)

    def test_long_stub_quasi_periods_and_modified_following(self):
        row = quote(fixture("long-first"))["cashFlows"][0]
        self.assertEqual(row["accrualEnd"], "2027-03-31")
        self.assertEqual(row["paymentDate"], "2027-03-30")
        self.assertEqual(len(row["referencePeriods"]), 2)
        expected = D(140) / (D(183) * 2) + D(".5")
        self.assertTrue(close(row["dayCountFraction"], expected, "1e-15"))

    def test_short_first_month_end_leap_grid(self):
        data = fixture("long-first")
        data["bond"].update(issueDate="2024-01-15", maturityDate="2028-08-31", stub="SHORT_FIRST")
        request = Request.parse(data)
        rows = schedule(request.bond, request.calendar)
        self.assertEqual(rows[0].end, date(2024, 2, 29))
        self.assertEqual(rows[1].end, date(2024, 8, 31))
        self.assertLess(rows[0].fraction, D(".5"))

    def test_first_and_last_stub_variants(self):
        for stub, first, expected_refs in (
            ("SHORT_FIRST", True, 1), ("LONG_FIRST", True, 2),
            ("SHORT_LAST", False, 1), ("LONG_LAST", False, 2),
        ):
            with self.subTest(stub=stub):
                data = fixture("fixed")
                data["bond"].update(issueDate="2025-11-18", stub=stub)
                request = Request.parse(data)
                rows = schedule(request.bond, request.calendar)
                boundary = rows[0] if first else rows[-1]
                self.assertEqual(len(boundary.references), expected_refs)
                self.assertLess(boundary.fraction, D(".5")) if expected_refs == 1 else self.assertGreater(boundary.fraction, D(".5"))

    def test_explicit_coupon_boundary_excludes_paid_cash(self):
        data = fixture("fixed")
        data["settlementDate"] = "2027-06-03"
        row = quote(data)
        self.assertEqual(row["price"]["accruedAmount"], "0.00000000")
        self.assertTrue(all(c["pvPer100"] == "0.00000000" for c in row["cashFlows"] if c["status"] == "PAID"))

    def test_ex_day_inclusive_preserves_principal_and_negative_accrued(self):
        data = fixture("ex-coupon")
        data["market"]["asOf"] = "2026-12-01"
        data["settlementDate"] = "2026-12-01"
        before = quote(data)
        data["settlementDate"] = "2026-12-02"
        on = quote(data)
        next_before = next(c for c in before["cashFlows"] if c["status"] != "PAID")
        next_after = next(c for c in on["cashFlows"] if c["status"] != "PAID")
        self.assertGreater(D(next_before["entitledCoupon"]), 0)
        self.assertEqual(next_after["entitledCoupon"], "0.00000000")
        self.assertEqual(next_after["entitledPrincipal"], "200000.00000000")
        self.assertLess(D(on["price"]["accruedAmount"]), 0)

    def test_amortization_conserves_principal_and_reduces_next_coupon(self):
        data = fixture("ex-coupon")
        rows = quote(data)["cashFlows"]
        self.assertEqual(sum(D(c["scheduledPrincipal"]) for c in rows), D(data["bond"]["face"]))
        pay = next(i for i, flow in enumerate(rows) if flow["paymentDate"] == "2026-12-07")
        self.assertEqual(rows[pay + 1]["openingPrincipal"], "800000.00000000")
        self.assertEqual(D(rows[pay + 1]["scheduledCoupon"]), D("33000"))

    def test_settlement_lag_skips_weekend_and_holiday(self):
        data = fixture("fixed")
        data["tradeDate"] = "2026-12-04"
        data["calendar"]["holidays"].append("2026-12-07")
        self.assertEqual(quote(data)["settlementDate"], "2026-12-08")

    def test_unadjusted_accrual_while_payment_crosses_weekend(self):
        data = fixture("ex-coupon")
        data["bond"]["exCouponDays"] = 0
        data["market"]["asOf"] = "2024-12-06"
        data["market"]["zeroRates"].insert(0, {"date": "2025-01-10", "rate": "0.051"})
        data["tradeDate"] = "2024-12-06"
        data["settlementDate"] = "2025-06-09"
        result = quote(data)
        row = next(x for x in result["cashFlows"] if x["accrualEnd"] == "2025-06-07")
        self.assertEqual(row["paymentDate"], "2025-06-09")
        self.assertEqual(row["status"], "PAID")
        self.assertGreater(D(result["price"]["accruedAmount"]), 0)


class ValidationAndReplayTests(unittest.TestCase):
    def rejects(self, data, code):
        with self.assertRaises(InputError) as error:
            quote(data)
        self.assertEqual(error.exception.detail["code"], code)

    def test_max_precision_decimal_canonical_roundtrip(self):
        data = fixture("long-first")
        data["bond"]["couponRate"] = "1.23456789012345678901234e-24"
        result = quote(data)
        canonical = result["audit"]["request"]["bond"]["couponRate"]
        self.assertEqual(len(canonical.split(".")[1]), 47)
        self.assertEqual(D(canonical), D(data["bond"]["couponRate"]))
        self.assertTrue(replay(result)["verified"])

    def test_existing_v1_0_0_receipt_can_still_be_verified(self):
        receipt_path = Path(__file__).parent / "fixtures/replay-v1.0.0.json"
        original = json_load(receipt_path.read_text(encoding="utf-8"))
        self.assertTrue(replay(original)["verified"])
        original["price"]["cleanPer100"] = "100"
        self.assertFalse(replay(original)["verified"])

    def test_stale_or_future_market_fails(self):
        data = fixture("fixed")
        data["tradeDate"] = "2026-12-10"
        self.rejects(data, "STALE_MARKET")
        data["tradeDate"] = "2026-12-02"
        self.rejects(data, "FUTURE_MARKET")

    def test_horizon_fail_closed(self):
        data = fixture("fixed")
        data["market"]["zeroRates"].pop()
        self.rejects(data, "CURVE_HORIZON")

    def test_matured_and_invalid_weekend_settlement(self):
        data = fixture("zero")
        data["settlementDate"] = "2026-12-06"
        self.rejects(data, "INVALID_SETTLEMENT")
        data["settlementDate"] = "2028-12-04"
        self.rejects(data, "MATURED")

    def test_before_issue(self):
        data = fixture("fixed")
        data["bond"]["issueDate"] = "2027-12-03"
        self.rejects(data, "BEFORE_ISSUE")

    def test_reject_invalid_schedule_and_principal(self):
        data = fixture("fixed")
        data["bond"]["issueDate"] = "2025-12-02"
        self.rejects(data, "STUB_REQUIRED")
        data = fixture("ex-coupon")
        data["bond"]["amortizations"][0]["amount"] = "1000000"
        self.rejects(data, "OVER_AMORTIZATION")
        data["bond"]["amortizations"][0]["date"] = "2026-12-04"
        self.rejects(data, "INVALID_AMORTIZATION_DATE")

    def test_invalid_curve_duplicate_or_anchor(self):
        data = fixture("fixed")
        data["market"]["zeroRates"].append(data["market"]["zeroRates"][0])
        self.rejects(data, "INVALID_CURVE")
        data["market"]["zeroRates"].pop()
        data["market"]["zeroRates"][0]["date"] = "2026-12-03"
        self.rejects(data, "INVALID_CURVE")

    def test_invalid_yield_floor(self):
        data = fixture("excel-price")
        data["pricing"]["yield"] = "-2"
        self.rejects(data, "INVALID_YIELD")

    def test_demand_rejects_unidentified_or_upward_sloping_fit(self):
        data = fixture("fixed")
        data["pricing"]["demand"] = {"observations": [{"price": 100, "quantity": q} for q in range(5, 10)]}
        self.rejects(data, "DEMAND_PRICE_VARIATION")
        data["pricing"]["demand"] = {"observations": [{"price": p, "quantity": p * 10} for p in range(97, 102)]}
        self.rejects(data, "DEMAND_SLOPE")

    def test_duplicate_keys_and_nonfinite_json(self):
        for raw in ('{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}'):
            with self.subTest(raw=raw), self.assertRaises(InputError):
                json_load(raw)

    def test_quote_digest_and_replay_detect_tampering(self):
        result = quote(fixture("ex-coupon"))
        self.assertTrue(replay(result)["verified"])
        altered = deepcopy(result)
        altered["price"]["cleanPer100"] = "300.00000000"
        self.assertFalse(replay(altered)["verified"])
        result["audit"]["request"]["bond"]["couponRate"] = "0.05"
        self.assertFalse(replay(result)["verified"])

    def test_input_order_and_decimal_trailing_zeros_are_canonical(self):
        data = fixture("fixed")
        first = quote(data)
        data["market"]["zeroRates"].reverse()
        data["calendar"]["holidays"].reverse()
        data["pricing"]["shockBps"].reverse()
        data["bond"]["couponRate"] += "00"
        self.assertEqual(first, quote(data))

    def test_isolated_decimal_context_and_concurrent_replay(self):
        data = fixture("fixed")
        expected = quote(data)
        with localcontext() as ambient:
            ambient.prec = 8
            ambient.rounding = ROUND_DOWN
            self.assertEqual(expected, quote(data))
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertTrue(all(x == expected for x in pool.map(quote, [data] * 20)))

    def test_batch_preserves_order_and_isolates_error(self):
        result = batch(fixture("batch"))
        self.assertEqual((result["accepted"], result["rejected"]), (3, 1))
        self.assertEqual([item["index"] for item in result["rows"]], [0, 1, 2, 3])
        self.assertEqual(result["rows"][2]["error"]["code"], "CURRENCY_MISMATCH")

    def test_batch_shared_pricing_override_and_error_precedence(self):
        data = fixture("batch")
        data["pricing"] = {"zSpreadBps": "invalid"}
        data["quotes"][1]["pricing"] = {"model": "CURVE", "zSpreadBps": "12.5"}
        result = batch(data)
        self.assertEqual(result["accepted"], 1)
        expected_request = {key: value for key, value in data.items() if key != "quotes"}
        expected_request.update(data["quotes"][1])
        self.assertEqual(result["rows"][1]["quote"], quote(expected_request, full=False))
        self.assertEqual(result["rows"][0]["error"]["code"], "INVALID_DECIMAL")
        self.assertEqual(result["rows"][2]["error"]["code"], "CURRENCY_MISMATCH")


if __name__ == "__main__":
    unittest.main()
