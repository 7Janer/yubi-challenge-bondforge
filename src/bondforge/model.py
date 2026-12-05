"""Validated, immutable inputs shared by the CLI, HTTP adapter and valuation core."""

from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
import hashlib
import json
import re

PRECISION = Context(prec=42, rounding=ROUND_HALF_EVEN)
ZERO = Decimal(0)
ONE = Decimal(1)
BPS = Decimal("0.0001")
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,63}")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Canonical fixed-point text can need 47 fractional places for a 24-digit input at 1e-24.
DECIMAL_TEXT = re.compile(r"[+-]?(?:\d{1,32}(?:\.\d{0,48})?|\.\d{1,48})(?:[eE][+-]?\d{1,3})?")
DAY_COUNTS = ("ACT_360", "ACT_365F", "ACT_ACT_ISDA", "ACT_ACT_ICMA", "30E_360", "30E_360_ISDA")
ROLLS = ("UNADJUSTED", "FOLLOWING", "MODIFIED_FOLLOWING", "PRECEDING")
STUBS = ("NONE", "SHORT_FIRST", "LONG_FIRST", "SHORT_LAST", "LONG_LAST")


class InputError(ValueError):
    def __init__(self, code, message, field=None):
        super().__init__(message)
        self.detail = {"code": code, "message": message}
        if field is not None:
            self.detail["field"] = field


def expect_object(value, field, allowed, required=()):
    if not isinstance(value, dict):
        raise InputError("INVALID_OBJECT", "Expected a JSON object.", field)
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise InputError("UNKNOWN_FIELD", f"Unknown field {unknown[0]!r}.", field)
    for key in required:
        if key not in value:
            raise InputError("MISSING_FIELD", "A required field is missing.", f"{field}.{key}")
    return value


def expect_list(value, field, maximum, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise InputError("INVALID_LIST", f"Expected an array with {minimum}–{maximum} entries.", field)
    return value


def number(value, field, minimum, maximum):
    if not isinstance(value, (str, Decimal, int)) or isinstance(value, bool):
        raise InputError("INVALID_DECIMAL", "Use a decimal string or a JSON number.", field)
    if not DECIMAL_TEXT.fullmatch(str(value)):
        raise InputError("INVALID_DECIMAL", "Expected a finite base-10 decimal.", field)
    d = Decimal(value)
    if not Decimal(minimum) <= d <= Decimal(maximum):
        raise InputError("OUT_OF_RANGE", f"Expected a value from {minimum} to {maximum}.", field)
    if d and d.adjusted() < -24:
        raise InputError("OUT_OF_RANGE", "Smallest nonzero magnitude is 1e-24.", field)
    digits = d.as_tuple().digits
    significant = len(digits) - next((i for i, x in enumerate(reversed(digits)) if x), 0)
    if significant > 24:
        raise InputError("OUT_OF_RANGE", "Use at most 24 significant digits.", field)
    return ZERO if not d else d


def integer(value, field, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise InputError("INVALID_INTEGER", f"Expected an integer from {minimum} to {maximum}.", field)
    return value


def boolean(value, field):
    if type(value) is not bool:
        raise InputError("INVALID_BOOLEAN", "Use true or false.", field)
    return value


def choice(value, field, options):
    if value not in options:
        raise InputError("INVALID_CHOICE", f"Choose one of {', '.join(map(str, options))}.", field)
    return value


def identifier(value, field):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise InputError("INVALID_IDENTIFIER", "Use 1–64 letters, digits, spaces, dots, hyphens or underscores.", field)
    return value


def currency(value, field):
    if not isinstance(value, str) or not re.fullmatch("[A-Z]{3}", value):
        raise InputError("INVALID_CURRENCY", "Use a three-letter uppercase currency code.", field)
    return value


def day(value, field):
    if isinstance(value, str) and ISO_DATE.fullmatch(value):
        try:
            result = date.fromisoformat(value)
            if 1901 <= result.year <= 2199:
                return result
        except ValueError:
            pass
    raise InputError("INVALID_DATE", "Use a valid ISO date from 1901 through 2199.", field)


def decimal_text(d):
    if not d:
        return "0"
    raw = format(d, "f")
    return raw.rstrip("0").rstrip(".") if "." in raw else raw


def fixed(d, places=8, *, compact=True):
    if compact and d.adjusted() >= PRECISION.prec:
        return format(d, f".{PRECISION.prec - 1}E")
    text = format(d, f".{places}f")
    return text[1:] if text.startswith("-") and not Decimal(text) else text


def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


@dataclass(frozen=True)
class Bond:
    id: str
    currency: str
    face: Decimal
    annual_coupon: Decimal
    issue: date
    maturity: date
    frequency: int
    day_count: str
    roll: str
    stub: str
    end_of_month: bool
    settlement_lag: int
    ex_coupon_days: int
    amortizations: tuple

    @classmethod
    def parse(cls, value):
        required = ("id", "currency", "face", "couponRate", "issueDate", "maturityDate")
        optional = ("frequency", "dayCount", "businessDay", "stub", "endOfMonth",
                    "settlementLag", "exCouponDays", "amortizations")
        b = expect_object(value, "bond", required + optional, required)
        issue = day(b["issueDate"], "bond.issueDate")
        maturity = day(b["maturityDate"], "bond.maturityDate")
        if not 0 < (maturity - issue).days <= 60 * 366:
            raise InputError("INVALID_TERM", "Maturity must follow issue by at most 60 years.", "bond.maturityDate")
        amortizations = []
        for row in expect_list(b.get("amortizations", []), "bond.amortizations", 120):
            item = expect_object(row, "amortization", ("date", "amount"), ("date", "amount"))
            amortizations.append((day(item["date"], "amortization.date"),
                                  number(item["amount"], "amortization.amount", "0.000001", "1000000000000")))
        if len({d for d, _ in amortizations}) != len(amortizations):
            raise InputError("DUPLICATE_AMORTIZATION", "Use one amortization per date.", "bond.amortizations")
        frequency = integer(b.get("frequency", 2), "bond.frequency", 1, 12)
        return cls(identifier(b["id"], "bond.id"), currency(b["currency"], "bond.currency"),
                   number(b["face"], "bond.face", "0.01", "1000000000000"),
                   number(b["couponRate"], "bond.couponRate", 0, 1), issue, maturity,
                   choice(frequency, "bond.frequency", (1, 2, 4, 12)),
                   choice(b.get("dayCount", "ACT_ACT_ICMA"), "bond.dayCount", DAY_COUNTS),
                   choice(b.get("businessDay", "MODIFIED_FOLLOWING"), "bond.businessDay", ROLLS),
                   choice(b.get("stub", "NONE"), "bond.stub", STUBS),
                   boolean(b.get("endOfMonth", False), "bond.endOfMonth"),
                   integer(b.get("settlementLag", 1), "bond.settlementLag", 0, 10),
                   integer(b.get("exCouponDays", 0), "bond.exCouponDays", 0, 15),
                   tuple(sorted(amortizations)))

    def canonical(self):
        return {"id": self.id, "currency": self.currency, "face": decimal_text(self.face),
                "couponRate": decimal_text(self.annual_coupon), "issueDate": self.issue.isoformat(),
                "maturityDate": self.maturity.isoformat(), "frequency": self.frequency,
                "dayCount": self.day_count, "businessDay": self.roll, "stub": self.stub,
                "endOfMonth": self.end_of_month, "settlementLag": self.settlement_lag,
                "exCouponDays": self.ex_coupon_days,
                "amortizations": [{"date": d.isoformat(), "amount": decimal_text(a)}
                                  for d, a in self.amortizations]}


@dataclass(frozen=True)
class Calendar:
    id: str
    holidays: frozenset

    @classmethod
    def parse(cls, value):
        c = expect_object(value, "calendar", ("id", "holidays"))
        holidays = expect_list(c.get("holidays", []), "calendar.holidays", 2000)
        return cls(identifier(c.get("id", "WEEKENDS"), "calendar.id"),
                   frozenset(day(d, "calendar.holidays") for d in holidays))

    def canonical(self):
        return {"id": self.id, "holidays": sorted(d.isoformat() for d in self.holidays)}


@dataclass(frozen=True)
class Market:
    id: str
    currency: str
    as_of: date
    nodes: tuple

    @classmethod
    def parse(cls, value):
        fields = ("id", "currency", "asOf", "zeroRates")
        m = expect_object(value, "market", fields, fields)
        anchor = day(m["asOf"], "market.asOf")
        nodes = []
        for item in expect_list(m["zeroRates"], "market.zeroRates", 80, 1):
            node = expect_object(item, "zeroRate", ("date", "rate"), ("date", "rate"))
            nodes.append((day(node["date"], "zeroRate.date"), number(node["rate"], "zeroRate.rate", -1, 1)))
        dates = {d for d, _ in nodes}
        if len(dates) != len(nodes) or min(dates) <= anchor:
            raise InputError("INVALID_CURVE", "Node dates must be distinct and later than asOf.", "market.zeroRates")
        return cls(identifier(m["id"], "market.id"), currency(m["currency"], "market.currency"),
                   anchor, tuple(sorted(nodes)))

    def canonical(self):
        return {"id": self.id, "currency": self.currency, "asOf": self.as_of.isoformat(),
                "zeroRates": [{"date": d.isoformat(), "rate": decimal_text(r)} for d, r in self.nodes]}


@dataclass(frozen=True)
class Demand:
    reference_price: Decimal
    reference_quantity: Decimal
    elasticity: Decimal
    observations: tuple = ()
    r_squared: Decimal | None = None
    slope_error: Decimal | None = None

    @classmethod
    def parse(cls, value):
        fields = ("referencePrice", "referenceQuantity", "elasticity")
        d = expect_object(value, "pricing.demand", fields + ("observations",))
        if "observations" in d:
            if len(d) != 1:
                raise InputError("INCOMPATIBLE_DEMAND", "Supply observations or explicit demand parameters.", "pricing.demand")
            observations = []
            for item in expect_list(d["observations"], "pricing.demand.observations", 100, 5):
                row = expect_object(item, "observation", ("price", "quantity"), ("price", "quantity"))
                observations.append((number(row["price"], "observation.price", "0.01", "1000000"),
                                     number(row["quantity"], "observation.quantity", "0.01", "1000000000")))
            return cls.fit(tuple(sorted(observations)))
        expect_object(d, "pricing.demand", fields, fields)
        return cls(number(d["referencePrice"], "pricing.demand.referencePrice", "0.01", "1000000"),
                   number(d["referenceQuantity"], "pricing.demand.referenceQuantity", "0.01", "1000000000"),
                   number(d["elasticity"], "pricing.demand.elasticity", 0, 10))

    @classmethod
    def fit(cls, observations):
        with localcontext(PRECISION):
            xs = [p.ln() for p, _ in observations]
            ys = [q.ln() for _, q in observations]
            n = len(xs)
            x_bar, y_bar = sum(xs, ZERO) / n, sum(ys, ZERO) / n
            centered = tuple((x - x_bar, y - y_bar) for x, y in zip(xs, ys))
            sxx = sum((x * x for x, _ in centered), ZERO)
            if sxx < Decimal("1e-12"):
                raise InputError("DEMAND_PRICE_VARIATION", "Observed prices need more variation.", "pricing.demand.observations")
            if len({quantity for _, quantity in observations}) == 1:
                return cls(x_bar.exp(), observations[0][1], ZERO, observations, None, ZERO)
            slope = sum((x * y for x, y in centered), ZERO) / sxx
            if not Decimal(-10) <= slope <= ZERO:
                raise InputError("DEMAND_SLOPE", "Observed log-log slope must fall between -10 and 0.", "pricing.demand.observations")
            syy = sum((y * y for _, y in centered), ZERO)
            residual = sum(((y - slope * x) ** 2 for x, y in centered), ZERO)
            r_squared = max(ZERO, ONE - residual / syy) if syy else None
            slope_error = (residual / (n - 2) / sxx).sqrt()
            return cls(x_bar.exp(), y_bar.exp(), -slope, observations, r_squared, slope_error)

    def canonical(self):
        if self.observations:
            return {"observations": [{"price": decimal_text(p), "quantity": decimal_text(q)}
                                     for p, q in self.observations]}
        return {"referencePrice": decimal_text(self.reference_price),
                "referenceQuantity": decimal_text(self.reference_quantity),
                "elasticity": decimal_text(self.elasticity)}

    def outside_range(self, price):
        if not self.observations:
            return None
        return not self.observations[0][0] <= price <= self.observations[-1][0]


@dataclass(frozen=True)
class Options:
    model: str
    spread: Decimal
    yield_rate: Decimal | None
    yield_basis: str
    shocks: tuple
    key_rates: bool
    demand: Demand | None

    @classmethod
    def parse(cls, value):
        fields = ("model", "zSpreadBps", "yield", "yieldBasis", "shockBps", "keyRates", "demand")
        p = expect_object(value, "pricing", fields)
        model = choice(p.get("model", "CURVE"), "pricing.model", ("CURVE", "YIELD"))
        if model == "CURVE" and "yield" in p or model == "YIELD" and "zSpreadBps" in p:
            raise InputError("INCOMPATIBLE_PRICING", "CURVE takes zSpreadBps and YIELD takes yield.", "pricing")
        if model == "YIELD" and "yield" not in p:
            raise InputError("MISSING_FIELD", "Supply the nominal annual yield.", "pricing.yield")
        keys = boolean(p.get("keyRates", model == "CURVE"), "pricing.keyRates")
        if keys and model == "YIELD":
            raise InputError("INCOMPATIBLE_PRICING", "Key-rate DV01 requires CURVE pricing.", "pricing.keyRates")
        shocks = expect_list(p.get("shockBps", [-100, -50, -25, 0, 25, 50, 100]), "pricing.shockBps", 21)
        values = {number(x, "pricing.shockBps", "-10000", "10000") for x in shocks}
        return cls(model, number(p.get("zSpreadBps", 0), "pricing.zSpreadBps", "-10000", "10000"),
                   number(p["yield"], "pricing.yield", "-12", "100") if "yield" in p else None,
                   choice(p.get("yieldBasis", "ACT_365F"), "pricing.yieldBasis", ("ACT_365F", "COUPON")),
                   tuple(sorted(values)), keys, Demand.parse(p["demand"]) if "demand" in p else None)

    def canonical(self):
        obj = {"model": self.model, "yieldBasis": self.yield_basis, "keyRates": self.key_rates,
               "shockBps": [decimal_text(x) for x in self.shocks]}
        if self.model == "CURVE":
            obj["zSpreadBps"] = decimal_text(self.spread)
        else:
            obj["yield"] = decimal_text(self.yield_rate)
        if self.demand is not None:
            obj["demand"] = self.demand.canonical()
        return obj


@dataclass(frozen=True)
class Request:
    bond: Bond
    market: Market
    calendar: Calendar
    trade: date
    settlement: date | None
    max_market_age: int
    options: Options

    @classmethod
    def parse(cls, value, *, market=None, calendar=None, options=None):
        fields = ("bond", "market", "calendar", "tradeDate", "settlementDate", "maxMarketAgeDays", "pricing")
        r = expect_object(value, "quote", fields, ("bond", "market"))
        bond = Bond.parse(r["bond"])
        market = market if market is not None else Market.parse(r["market"])
        if bond.currency != market.currency:
            raise InputError("CURRENCY_MISMATCH", "Instrument and curve currencies must match.", "market.currency")
        trade = day(r["tradeDate"], "tradeDate") if "tradeDate" in r else market.as_of
        max_age = integer(r.get("maxMarketAgeDays", 2), "maxMarketAgeDays", 0, 30)
        age = (trade - market.as_of).days
        if age < 0:
            raise InputError("FUTURE_MARKET", "Snapshot is later than the trade date.", "tradeDate")
        if age > max_age:
            raise InputError("STALE_MARKET", f"Snapshot is {age} calendar days old. Limit is {max_age}.", "tradeDate")
        return cls(bond, market, calendar if calendar is not None else Calendar.parse(r.get("calendar", {})), trade,
                   day(r["settlementDate"], "settlementDate") if "settlementDate" in r else None,
                   max_age, options if options is not None else Options.parse(r.get("pricing", {})))

    def canonical(self):
        obj = {"bond": self.bond.canonical(), "market": self.market.canonical(),
               "calendar": self.calendar.canonical(), "tradeDate": self.trade.isoformat(),
               "maxMarketAgeDays": self.max_market_age, "pricing": self.options.canonical()}
        if self.settlement is not None:
            obj["settlementDate"] = self.settlement.isoformat()
        return obj


def json_load(raw):
    def reject(token):
        raise InputError("INVALID_JSON", f"{token} is not a finite JSON number.")

    def unique_pairs(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise InputError("DUPLICATE_KEY", f"Duplicate JSON property {key!r}.")
            value[key] = item
        return value

    try:
        return json.loads(raw, parse_float=Decimal, parse_constant=reject, object_pairs_hook=unique_pairs)
    except (ValueError, ArithmeticError, RecursionError) as exc:
        if isinstance(exc, InputError):
            raise
        raise InputError("INVALID_JSON", "Expected a well-formed UTF-8 JSON document.") from exc
