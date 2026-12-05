"""Unadjusted coupon grids, reference periods, cash flows and settlement entitlement."""

from bisect import bisect_left, bisect_right
from calendar import isleap, monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from functools import lru_cache

from .model import ONE, PRECISION, ZERO, InputError


def is_business(day, calendar):
    return day.weekday() < 5 and day not in calendar.holidays


def business_shift(day, days, calendar):
    direction = 1 if days >= 0 else -1
    for _ in range(abs(days)):
        day += timedelta(days=direction)
        while not is_business(day, calendar):
            day += timedelta(days=direction)
    return day


def roll_date(day, rule, calendar):
    if rule == "UNADJUSTED" or is_business(day, calendar):
        return day
    direction = -1 if rule == "PRECEDING" else 1
    rolled = business_shift(day, direction, calendar)
    if rule == "MODIFIED_FOLLOWING" and rolled.month != day.month:
        rolled = business_shift(day, -1, calendar)
    return rolled


def last_day(day):
    return day.day == monthrange(day.year, day.month)[1]


def month_roll(anchor, months, end_of_month):
    year, month = divmod(anchor.year * 12 + anchor.month - 1 + months, 12)
    last = monthrange(year, month + 1)[1]
    return date(year, month + 1, last if end_of_month else min(last, anchor.day))


def _grid(bond):
    """Return chronological accrual boundaries and the surrounding nominal coupon grid."""
    forward = bond.stub.endswith("LAST")
    anchor = bond.issue if forward else bond.maturity
    other = bond.maturity if forward else bond.issue
    if bond.end_of_month and not last_day(anchor):
        raise InputError("EOM_ANCHOR", "End-of-month schedules require a month-end roll anchor.", "bond.endOfMonth")
    step = 12 // bond.frequency * (1 if forward else -1)
    nominal = [anchor]
    while True:
        next_date = month_roll(anchor, len(nominal) * step, bond.end_of_month)
        nominal.append(next_date)
        if (next_date >= other if forward else next_date <= other):
            break
    regular = nominal[-1] == other
    if regular and bond.stub != "NONE":
        raise InputError("UNEXPECTED_STUB", "Dates form a regular grid. Use stub NONE.", "bond.stub")
    if not regular and bond.stub == "NONE":
        raise InputError("STUB_REQUIRED", "Dates are off the regular grid. Choose a first or last stub.", "bond.stub")
    accrual = nominal.copy()
    if not regular:
        accrual[-1] = other
        if bond.stub.startswith("LONG"):
            if len(accrual) < 3:
                raise InputError("LONG_STUB_TOO_SHORT", "A long stub must absorb a full coupon period.", "bond.stub")
            del accrual[-2]
    return (accrual, nominal) if forward else (list(reversed(accrual)), list(reversed(nominal)))


def year_fraction(start, end, method, references=(), frequency=1, maturity=None):
    if start >= end:
        return ZERO
    if method in ("ACT_360", "ACT_365F"):
        return Decimal((end - start).days) / (360 if method == "ACT_360" else 365)
    if method == "ACT_ACT_ISDA":
        result = ZERO
        while start < end:
            cut = min(date(start.year + 1, 1, 1), end)
            result += Decimal((cut - start).days) / (366 if isleap(start.year) else 365)
            start = cut
        return result
    if method == "ACT_ACT_ICMA":
        return sum((Decimal((min(end, right) - max(start, left)).days) /
                    ((right - left).days * frequency)
                    for left, right in references if start < right and end > left), ZERO)
    if method == "30E_360_ISDA":
        d1 = 30 if last_day(start) else start.day
        d2 = 30 if last_day(end) and not (end == maturity and end.month == 2) else end.day
    else:
        d1, d2 = min(30, start.day), min(30, end.day)
    return Decimal(360 * (end.year - start.year) + 30 * (end.month - start.month) + d2 - d1) / 360


@dataclass(frozen=True)
class Flow:
    start: date
    end: date
    payment: date
    ex_date: date
    references: tuple
    fraction: Decimal
    opening: Decimal
    coupon: Decimal
    principal: Decimal


@lru_cache(maxsize=256)
def schedule(bond, calendar):
    boundaries, nominal = _grid(bond)
    amortizations = dict(bond.amortizations)
    if not set(amortizations).issubset(boundaries[1:-1]):
        raise InputError("INVALID_AMORTIZATION_DATE", "Use an intermediate unadjusted coupon date.", "bond.amortizations")
    references = tuple(zip(nominal, nominal[1:]))
    flows = []
    balance = bond.face
    with localcontext(PRECISION):
        for start, end in zip(boundaries, boundaries[1:]):
            first = bisect_right(nominal, start) - 1
            last = bisect_left(nominal, end)
            applicable = references[first:last]
            fraction = year_fraction(start, end, bond.day_count, applicable, bond.frequency, bond.maturity)
            if fraction <= ZERO:
                raise InputError("ZERO_COUPON_PERIOD", "Day count produced a nonpositive coupon fraction.", "bond.dayCount")
            coupon = balance * bond.annual_coupon * fraction
            principal = balance if end == bond.maturity else amortizations.get(end, ZERO)
            if end != bond.maturity and principal >= balance:
                raise InputError("OVER_AMORTIZATION", "Leave positive principal outstanding until maturity.", "bond.amortizations")
            payment = roll_date(end, bond.roll, calendar)
            if payment <= bond.issue or flows and payment <= flows[-1].payment:
                raise InputError("PAYMENT_ORDER", "Adjusted payments must follow issue and each other.", "bond.businessDay")
            ex_date = business_shift(payment, -bond.ex_coupon_days, calendar)
            flows.append(Flow(start, end, payment, ex_date, applicable, fraction, balance, coupon, principal))
            balance -= principal
    return tuple(flows)


@dataclass(frozen=True)
class Entitled:
    flow: Flow
    status: str
    elapsed: Decimal
    coupon: Decimal
    principal: Decimal
    accrued: Decimal
    yield_time: Decimal


@dataclass(frozen=True)
class Prepared:
    settlement: date
    flows: tuple
    accrued: Decimal
    scale: Decimal


@lru_cache(maxsize=512)
def prepare(bond, calendar, settlement, yield_basis):
    if settlement < bond.issue:
        raise InputError("BEFORE_ISSUE", "Settlement cannot precede issue.", "settlementDate")
    periods = schedule(bond, calendar)
    if settlement >= periods[-1].payment:
        raise InputError("MATURED", "There are no payments after settlement.", "settlementDate")
    if yield_basis == "COUPON" and bond.roll != "UNADJUSTED":
        raise InputError("INCOMPATIBLE_YIELD_BASIS", "COUPON yield basis requires UNADJUSTED payment dates.", "pricing.yieldBasis")
    with localcontext(PRECISION):
        entries = []
        coupon_clock = ZERO
        for flow in periods:
            if flow.payment <= settlement:
                entries.append(Entitled(flow, "PAID", ZERO, ZERO, ZERO, ZERO, ZERO))
                continue
            elapsed = year_fraction(flow.start, min(settlement, flow.end), bond.day_count,
                                    flow.references, bond.frequency, bond.maturity)
            elapsed = min(flow.fraction, elapsed)
            ex = settlement >= flow.ex_date and flow.coupon > ZERO
            entitled_coupon = ZERO if ex else flow.coupon
            accrued = flow.opening * bond.annual_coupon * elapsed
            if ex:
                accrued -= flow.coupon
            coupon_clock += flow.fraction - elapsed
            time = coupon_clock if yield_basis == "COUPON" else Decimal((flow.payment - settlement).days) / 365
            entries.append(Entitled(flow, "EX_COUPON" if ex else "ENTITLED", elapsed, entitled_coupon,
                                    flow.principal, accrued, time))
        return Prepared(settlement, tuple(entries), sum((flow.accrued for flow in entries), ZERO),
                        Decimal(100) / bond.face)


def effective_settlement(request):
    if request.settlement is not None:
        result = request.settlement
        if result < request.trade or not is_business(result, request.calendar):
            raise InputError("INVALID_SETTLEMENT", "Settle on a business day on or after trade.", "settlementDate")
        return result
    start = roll_date(request.trade, "FOLLOWING", request.calendar)
    return business_shift(start, request.bond.settlement_lag, request.calendar)
