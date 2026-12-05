"""Compare the engine against independent coupon and zero-curve reference calculations."""

from copy import deepcopy
from datetime import date, timedelta
from itertools import pairwise
from math import exp, expm1, log1p
from pathlib import Path
import argparse
import json
import random

from bondforge.model import json_load
from bondforge.pricing import quote
from bondforge.server import EXAMPLES

PRICE_TOLERANCE = 1e-8
YIELD_TOLERANCE = 1e-12


def fixture(name):
    return json_load((EXAMPLES / (name + ".json")).read_text(encoding="utf-8"))


def annuity_check():
    sample = fixture("excel-price")
    seed = 8206
    randomizer = random.Random(seed)
    errors = []
    for i in range(256):
        rate = randomizer.randint(0, 1300)
        yld = randomizer.randint(-500, 1800)
        years = randomizer.randint(1, 30)
        frequency = randomizer.choice((1, 2, 4, 12))
        config = deepcopy(sample)
        config["bond"].update(id=f"ANNUITY-{i}", issueDate="2025-03-03",
                              maturityDate=date(2025 + years, 3, 3).isoformat(),
                              couponRate=f"{rate / 10000:.4f}", frequency=frequency)
        config["market"].update(asOf="2025-03-03", zeroRates=[{"date": "2056-03-03", "rate": "0.06"}])
        config["pricing"].update(yieldBasis="COUPON")
        config["pricing"]["yield"] = f"{yld / 10000:.4f}"
        actual = float(quote(config, full=False)["price"]["dirtyPer100"])
        n = years * frequency
        periodic_yield = yld / 10000 / frequency
        coupon = 100 * rate / 10000 / frequency
        log_base = log1p(periodic_yield)
        expected = 100 * exp(-n * log_base)
        expected += coupon * (-expm1(-n * log_base) / periodic_yield if periodic_yield else n)
        error = abs(expected - actual)
        assert error < PRICE_TOLERANCE, (i, expected, actual)
        errors.append(error)
    return {"seed": seed, "matched": len(errors), "maxAbsoluteErrorPer100": max(errors),
            "reference": "Closed-form fixed-rate annuity plus principal. 30E/360, regular periods, settlement on issue."}


def flat_forward_discount(days, terms):
    """Use the interval's constant forward rate between discount-factor knots."""
    for (start, discount_start), (end, discount_end) in pairwise(terms):
        if start <= days <= end:
            return discount_start * (discount_end / discount_start) ** ((days - start) / (end - start))
    raise AssertionError(f"Unexpected reference curve horizon at day {days}")


def curve_check():
    sample = fixture("zero")
    seed = 4109
    randomizer = random.Random(seed)
    anchor = date.fromisoformat(sample["market"]["asOf"])
    price_errors = []
    yield_errors = []
    knot_days = (20, 85, 220, 625, 2600)
    for i in range(128):
        config = deepcopy(sample)
        settle_days = randomizer.randint(1, 410)
        settle = anchor + timedelta(days=settle_days)
        while settle.weekday() >= 5:
            settle += timedelta(days=1)
            settle_days += 1
        years = randomizer.randint(2, 6)
        frequency = randomizer.choice((1, 2, 4, 12))
        payment = date(anchor.year + years, anchor.month, anchor.day)
        payment_days = (payment - anchor).days
        rates = [randomizer.randint(-275, 1500) for _ in knot_days]
        spread = randomizer.randint(-155, 350)
        config["bond"].update(id=f"CURVE-{i:03}", issueDate=anchor.isoformat(), maturityDate=payment.isoformat(),
                              frequency=frequency, businessDay="UNADJUSTED")
        config["settlementDate"] = settle.isoformat()
        config["market"]["zeroRates"] = [
            {"date": (anchor + timedelta(days=d)).isoformat(), "rate": f"{r / 10000:.4f}"}
            for d, r in zip(knot_days, rates)
        ]
        config["pricing"] = {"model": "CURVE", "shockBps": [-50, 0, 50],
                             "zSpreadBps": spread, "keyRates": False}
        result = quote(config)
        terms = [(0, 1.0)] + [(d, exp(-r * d / 3_650_000)) for d, r in zip(knot_days, rates)]
        years_to_payment = (payment_days - settle_days) / 365
        ratio = flat_forward_discount(payment_days, terms) / flat_forward_discount(settle_days, terms)
        base_factor = ratio * exp(-spread * years_to_payment / 10000)
        for row in result["scenarios"]:
            expected = 100 * base_factor * exp(-int(row["shockBps"]) * years_to_payment / 10000)
            error = abs(float(row["cleanPer100"]) - expected)
            assert error < PRICE_TOLERANCE, (i, row, expected)
            price_errors.append(error)
        expected_yield = frequency * (base_factor ** (-1 / (frequency * years_to_payment)) - 1)
        error = abs(float(result["yieldToMaturity"]["annualRate"]) - expected_yield)
        assert error < YIELD_TOLERANCE, (i, expected_yield, result["yieldToMaturity"])
        yield_errors.append(error)
    return {"seed": seed, "matched": len(yield_errors), "shockComparisons": len(price_errors),
            "maxAbsoluteErrorPer100": max(price_errors), "maxAbsoluteAnnualYieldError": max(yield_errors),
            "reference": "Single redemption discounted by explicit constant-forward segments, with an analytic nominal yield."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    annuity = annuity_check()
    curve = curve_check()
    result = {"matched": annuity["matched"] + curve["matched"],
              "maxAbsoluteErrorPer100": max(annuity["maxAbsoluteErrorPer100"], curve["maxAbsoluteErrorPer100"]),
              "tolerancePer100": PRICE_TOLERANCE, "annualYieldTolerance": YIELD_TOLERANCE,
              "annuity": annuity, "curve": curve}
    payload = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")


if __name__ == "__main__":
    main()
