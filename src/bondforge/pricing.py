"""Pricing, sensitivities and replay. All monetary calculations stay in Decimal."""

from bisect import bisect_left
from dataclasses import dataclass
from decimal import Decimal, localcontext
from functools import lru_cache, partial

from . import VERSION
from .model import (BPS, ONE, PRECISION, ZERO, Calendar, InputError, Market, Options, Request,
                    decimal_text, digest, fixed, expect_object, expect_list)
from .schedule import effective_settlement, prepare

LEGACY_VERSION = "1.0.0"
legacy_fixed = partial(fixed, compact=False)


@dataclass(frozen=True)
class Curve:
    anchor: object
    times: tuple
    log_discounts: tuple

    def point(self, day):
        """Return log discount and its derivative with respect to each zero-rate knot."""
        elapsed = (day - self.anchor).days
        i = bisect_left(self.times, elapsed)
        if elapsed < 0 or i >= len(self.times):
            raise InputError("CURVE_HORIZON", f"{day} is outside the zero curve.", "market.zeroRates")
        if self.times[i] == elapsed:
            return self.log_discounts[i], {i: -Decimal(elapsed) / 365} if i else {}
        lo, hi = self.times[i - 1], self.times[i]
        w = Decimal(elapsed - lo) / (hi - lo)
        log_discount = (ONE - w) * self.log_discounts[i - 1] + w * self.log_discounts[i]
        gradient = {i: -w * hi / 365}
        if i > 1:
            gradient[i - 1] = -(ONE - w) * lo / 365
        return log_discount, gradient


@lru_cache(maxsize=128)
def curve_for(market):
    with localcontext(PRECISION):
        times = tuple((d - market.as_of).days for d, _ in market.nodes)
        return Curve(market.as_of, (0,) + times,
                     (ZERO,) + tuple(-rate * count / 365 for count, (_, rate) in zip(times, market.nodes)))


@dataclass(frozen=True)
class Discount:
    time: Decimal
    factor: Decimal
    loadings: tuple


@lru_cache(maxsize=512)
def compile_curve(market, settlement, payments, spread):
    """Compile deterministic settlement-forward discount factors and key-rate loadings."""
    with localcontext(PRECISION):
        curve = curve_for(market)
        start_log, start_gradient = curve.point(settlement)
        terms = []
        for payment in payments:
            time = Decimal((payment - settlement).days) / 365
            end_log, end_gradient = curve.point(payment)
            keys = sorted(start_gradient.keys() | end_gradient.keys())
            weights = tuple((k, end_gradient.get(k, ZERO) - start_gradient.get(k, ZERO)) for k in keys)
            terms.append(Discount(time, (end_log - start_log - spread * BPS * time).exp(), weights))
        return tuple(terms)


def discount_for_yield(rate, frequency, exponents):
    period_base = ONE + rate / frequency
    if period_base <= ZERO:
        raise InputError("INVALID_YIELD", "Yield must be greater than minus the coupon frequency.", "pricing.yield")
    log_base = period_base.ln()
    return tuple((-log_base * e).exp() for e in exponents)


def nominal_yield(target, amounts, exponents, frequency, *, legacy=False):
    """Invert positive cash flows in log-period-base space with a bracketed Newton step."""
    pairs = tuple((amount, e) for amount, e in zip(amounts, exponents) if amount and e)
    floor = sum((amount for amount, e in zip(amounts, exponents) if not e), ZERO)
    if not pairs or target <= floor:
        return None

    if not legacy:
        target -= floor
        floor = ZERO

    def value_and_slope(x):
        value, slope = floor, ZERO
        for amount, e in pairs:
            pv = amount * (-e * x).exp()
            value += pv
            slope -= e * pv
        return value, slope

    lower, upper = (Decimal(-8), Decimal(8)) if legacy else (Decimal(-60), (ONE + Decimal(100) / frequency).ln())
    if not value_and_slope(lower)[0] >= target >= value_and_slope(upper)[0]:
        return None
    x = ZERO
    tolerance = (max(target, ONE) if legacy else target) * Decimal("1e-27")
    for _ in range(100 if legacy else 160):
        value, slope = value_and_slope(x)
        delta = value - target
        if abs(delta) <= tolerance:
            return Decimal(frequency) * (x.exp() - ONE)
        if delta > ZERO:
            lower = x
        else:
            upper = x
        # The log-PV step remains useful when the target spans orders of magnitude.
        step = delta / slope if legacy else (value / target).ln() * value / slope
        candidate = x - step
        x = candidate if lower < candidate < upper else (lower + upper) / 2
    return None


@dataclass(frozen=True)
class Valuation:
    request: Request
    prepared: object
    future: tuple
    amounts: tuple
    exponents: tuple
    time_factors: tuple
    factors: tuple

    @classmethod
    def from_request(cls, request):
        option = request.options
        settled = effective_settlement(request)
        plan = prepare(request.bond, request.calendar, settled, option.yield_basis)
        future = tuple(e for e in plan.flows if e.status != "PAID")
        amounts = tuple(e.coupon + e.principal for e in future)
        exponents = tuple(e.yield_time * request.bond.frequency for e in future)
        if option.model == "CURVE":
            payments = tuple(e.flow.payment for e in future)
            time_factors = compile_curve(request.market, settled, payments, option.spread)
            factors = tuple(term.factor for term in time_factors)
        else:
            time_factors = ()
            factors = discount_for_yield(option.yield_rate, request.bond.frequency, exponents)
        return cls(request, plan, future, amounts, exponents, time_factors, factors)

    def present_value(self, factors):
        return sum((amount * factor for amount, factor in zip(self.amounts, factors)), ZERO)

    def shift_value(self, dirty, bump, *, legacy=False):
        if not bump:
            return dirty
        options = self.request.options
        if options.model == "YIELD":
            rate = options.yield_rate + bump * BPS
            frequency = self.request.bond.frequency
            if not legacy and rate <= -frequency:
                return None
            factors = discount_for_yield(rate, frequency, self.exponents)
        else:
            shift = bump * BPS
            factors = (term.factor * (-shift * term.time).exp() for term in self.time_factors)
        return self.present_value(factors)

    def key_rate_risk(self, fmt):
        # Terms whose interpolation does not touch a knot cancel in the central difference.
        values = [ZERO] * (len(self.request.market.nodes) + 1)
        for amount, term in zip(self.amounts, self.time_factors):
            base_pv = amount * term.factor
            for knot, loading in term.loadings:
                signed = loading * BPS
                values[knot] += base_pv * ((-signed).exp() - signed.exp()) / 2
        return [{"date": day.isoformat(), "dv01Per100": fmt(value * self.prepared.scale)}
                for (day, _), value in zip(self.request.market.nodes, values[1:])]


def prices(dirty, accrued, scale, fmt):
    clean = dirty - accrued
    return {"cleanPer100": fmt(clean * scale), "dirtyPer100": fmt(dirty * scale),
            "accruedPer100": fmt(accrued * scale), "cleanAmount": fmt(clean),
            "dirtyAmount": fmt(dirty), "accruedAmount": fmt(accrued)}


def demand_for(demand, clean, fmt):
    if demand is None or clean <= ZERO:
        return None
    ratio = clean / demand.reference_price
    return fmt(demand.reference_quantity * (-demand.elasticity * ratio.ln()).exp(), 4)


def demand_report(demand, clean, fmt):
    if demand is None:
        return None
    fit = None
    if demand.observations:
        fit = {"observationCount": len(demand.observations),
               "rSquared": fmt(demand.r_squared) if demand.r_squared is not None else None,
               "slopeStandardError": fmt(demand.slope_error),
               "minObservedPrice": decimal_text(demand.observations[0][0]),
               "maxObservedPrice": decimal_text(demand.observations[-1][0]),
               "outsideObservedRange": demand.outside_range(clean)}
    return {"method": "LOG_LOG_OLS" if fit is not None else "ASSUMED",
            "priceElasticity": fmt(-demand.elasticity), "hypotheticalQuantity": demand_for(demand, clean, fmt),
            "referencePrice": fmt(demand.reference_price), "referenceQuantity": fmt(demand.reference_quantity),
            "fit": fit}


def risk_report(value, dirty, down, up, fmt):
    scale = value.prepared.scale
    if down is None or up is None:
        return {"dv01Per100": None, "effectiveDuration": None, "convexity": None,
                "unavailableReason": "A symmetric 1 bp bump crosses the nominal compounding floor."}
    if dirty <= ZERO:
        return {"dv01Per100": fmt((down - up) * scale / 2), "effectiveDuration": None, "convexity": None}
    return {"dv01Per100": fmt((down - up) * scale / 2),
            "effectiveDuration": fmt((down - up) / (2 * BPS * dirty)),
            "convexity": fmt((down + up - 2 * dirty) / (BPS * BPS * dirty))}


def describe_flows(value, fmt):
    discounts = iter(value.factors)
    rows = []
    scale = value.prepared.scale
    for entry in value.prepared.flows:
        flow = entry.flow
        discount = next(discounts) if entry.status != "PAID" else ZERO
        row = {"accrualStart": flow.start.isoformat(), "accrualEnd": flow.end.isoformat(),
               "paymentDate": flow.payment.isoformat(), "exCouponDate": flow.ex_date.isoformat(),
               "referencePeriods": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in flow.references],
               "dayCountFraction": fmt(flow.fraction, 16), "elapsedFraction": fmt(entry.elapsed, 16),
               "status": entry.status, "openingPrincipal": fmt(flow.opening), "scheduledCoupon": fmt(flow.coupon),
               "scheduledPrincipal": fmt(flow.principal), "entitledCoupon": fmt(entry.coupon),
               "entitledPrincipal": fmt(entry.principal), "accruedAmount": fmt(entry.accrued),
               "discountFactor": fmt(discount, 16) if entry.status != "PAID" else None,
               "pvPer100": fmt((entry.coupon + entry.principal) * discount * scale)}
        rows.append(row)
    return rows


def quote(payload, *, full=True):
    return quote_request(Request.parse(payload), full=full)


def quote_request(request, *, full=True, engine_version=VERSION):
    legacy = engine_version == LEGACY_VERSION
    fmt = legacy_fixed if legacy else fixed
    with localcontext(PRECISION):
        value = Valuation.from_request(request)
        plan = value.prepared
        dirty = value.present_value(value.factors)
        out = {"instrumentId": request.bond.id, "currency": request.bond.currency, "model": request.options.model,
               "settlementDate": plan.settlement.isoformat(), "price": prices(dirty, plan.accrued, plan.scale, fmt)}
        if not full:
            return out

        canonical = request.canonical()
        options = request.options
        implied = options.yield_rate if options.model == "YIELD" else nominal_yield(
            dirty, value.amounts, value.exponents, request.bond.frequency, legacy=legacy)
        annual_rate = fmt(implied, 14) if implied is not None else None
        if not legacy and options.model == "YIELD" and Decimal(annual_rate) != implied:
            annual_rate = decimal_text(implied)
        ytm = {"annualRate": annual_rate, "basis": options.yield_basis,
               "compoundsPerYear": request.bond.frequency}
        shocks = set(options.shocks) | {Decimal(-1), ZERO, ONE}
        shifted = {bump: value.shift_value(dirty, bump, legacy=legacy) for bump in sorted(shocks)}
        scenarios = []
        for bump in options.shocks:
            pv = shifted[bump]
            if pv is None:
                scenarios.append({"shockBps": decimal_text(bump), "cleanPer100": None, "dirtyPer100": None,
                                  "hypotheticalQuantity": None, "outsideObservedRange": None,
                                  "error": {"code": "INVALID_SCENARIO_YIELD",
                                            "message": "The bumped yield crosses the nominal compounding floor."}})
                continue
            clean = (pv - plan.accrued) * plan.scale
            scenarios.append({"shockBps": decimal_text(bump), "cleanPer100": fmt(clean),
                              "dirtyPer100": fmt(pv * plan.scale),
                              "hypotheticalQuantity": demand_for(options.demand, clean, fmt),
                              "outsideObservedRange": options.demand.outside_range(clean) if options.demand else None})
        risk = risk_report(value, dirty, shifted[Decimal(-1)], shifted[ONE], fmt)
        risk["keyRates"] = value.key_rate_risk(fmt) if options.key_rates else []
        clean = (dirty - plan.accrued) * plan.scale
        demand = demand_report(options.demand, clean, fmt)
        out.update({"marketAsOf": request.market.as_of.isoformat(), "marketId": request.market.id,
                    "yieldToMaturity": ytm, "risk": risk, "demand": demand, "scenarios": scenarios,
                    "cashFlows": describe_flows(value, fmt)})
        out["audit"] = {"engineVersion": engine_version, "quoteId": digest({"engineVersion": engine_version, "request": canonical}),
                        "marketDigest": digest(canonical["market"]), "resultDigest": digest(out),
                        "request": canonical}
        return out


def replay(saved):
    if not isinstance(saved, dict) or not isinstance(saved.get("audit"), dict):
        raise InputError("MISSING_RECEIPT", "Supply the complete quote JSON with its audit fields.", "audit")
    receipt = saved["audit"]
    version = receipt.get("engineVersion")
    if version not in (LEGACY_VERSION, VERSION):
        raise InputError("VERSION_MISMATCH", f"Supported replay versions are {LEGACY_VERSION} and {VERSION}.", "audit.engineVersion")
    expected = quote_request(Request.parse(receipt.get("request")), engine_version=version)
    reported = {k: v for k, v in saved.items() if k != "audit"}
    try:
        original_hash = digest(reported)
    except (ValueError, TypeError, RecursionError) as exc:
        raise InputError("INVALID_RECEIPT", "Replay expects the exported quote unchanged.", "audit") from exc
    verified = receipt == expected["audit"] and original_hash == receipt.get("resultDigest")
    return {"verified": verified, "quoteId": expected["audit"]["quoteId"],
            "expectedResultDigest": expected["audit"]["resultDigest"], "suppliedResultDigest": original_hash}


def batch(payload):
    fields = ("market", "calendar", "tradeDate", "maxMarketAgeDays", "pricing", "quotes")
    obj = expect_object(payload, "batch", fields, ("market", "quotes"))
    shared = {k: v for k, v in obj.items() if k != "quotes"}
    items = expect_list(obj["quotes"], "batch.quotes", 200, 1)
    parsed = {}
    for argument, field, parser in (("market", "market", Market), ("calendar", "calendar", Calendar),
                                   ("options", "pricing", Options)):
        try:
            parsed[argument] = parser.parse(shared.get(field, {}))
        except InputError:
            # Revalidate bad shared fields in the row path to preserve error order and overrides.
            continue
    results = []
    accepted = 0
    for index, item in enumerate(items):
        try:
            row = expect_object(item, "batch.item", ("bond", "settlementDate", "pricing"), ("bond",))
            inherited = parsed if "pricing" not in row else {**parsed, "options": None}
            request = Request.parse({**shared, **row}, **inherited)
            result = quote_request(request, full=False)
            results.append({"index": index, "quote": result})
            accepted += 1
        except InputError as exc:
            results.append({"index": index, "error": exc.detail})
    return {"accepted": accepted, "rejected": len(items) - accepted, "rows": results}
