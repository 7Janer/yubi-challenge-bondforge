# Technical design

## Contract

BondForge values deterministic cash flows for fixed-rate bullets, zero-coupon bonds and fixed-rate amortizers. A request supplies the term sheet, a same-currency continuous zero curve, an optional holiday calendar, and valuation options. The economic entitlement is decided when cash flows are built. The pricer takes that entitlement as input.

| Boundary | Rules |
| --- | --- |
| Coupon grid | Frequencies 1, 2, 4 and 12. Issue anchors last-stub schedules. Maturity anchors first-stub and regular schedules. Off-grid dates require short or long stub treatment. |
| End of month | When enabled, the roll anchor must be a month end. Each date is derived from the original month offset, which avoids February drift. |
| Day counts | Act/360, Act/365F, Act/Act ISDA, Act/Act ICMA, 30E/360 and 30E/360 ISDA. Act/Act ICMA splits long periods at their nominal coupon boundaries. 30E/360 ISDA applies the February maturity exception. |
| Payment date | Unadjusted, Following, Modified Following or Preceding. Accrual dates are unadjusted. Payment dates must remain ascending. |
| Settlement | Explicit business day on or after trade, or following-roll trade plus the term sheet’s business-day lag. Accrual and transfer are interpreted at end of day. Payments dated on settlement are already detached. |
| Ex-coupon | The business-day cutoff is inclusive for the buyer’s coupon exclusion. Principal retains its own entitlement. On an unpaid ex-coupon cash flow, accrued interest equals elapsed accrual less the full coupon. |
| Amortization | Enter intermediate unadjusted coupon dates and fixed principal amounts. The period’s coupon accrues on opening principal. All remaining principal redeems on maturity. |
| Reference data | Saturday and Sunday are weekends. The caller supplies dated holidays. Examples use a versioned synthetic calendar. |
| Market data | Snapshot anchors the curve at log discount 0. The default age limit is two calendar days as measured against the requested trade date. Curve dates are unique, and coverage must extend to the last payment being discounted. |

## Calculation

An unadjusted coupon period carries zero or more references to nominal coupon dates. For an Act/Act ICMA slice, divide its actual day count by the corresponding nominal period’s actual days times annual frequency. Add the slice fractions. Scheduled coupon is opening principal × annual coupon × day-count fraction. For adjusted payment dates that cross the accrual boundary, the period retains its unadjusted dates. On dates before payment, an elapsed fraction is capped at the scheduled period fraction.

For a curve with as-of date \(a\), let \(t(d)=(d-a)/365\). At a dated knot, \(L(d)=-r(d)t(d)\), where \(L\) is log discount and \(r\) is its continuous zero rate. Between dated knots, interpolate \(L\) linearly. Each payment discount uses the same snapshot on both dates:

```text
forwardDiscount(settlement, payment) = exp(L(payment) − L(settlement) − z × (t(payment) − t(settlement)))
dirtyAmount = sum((entitledCoupon + entitledPrincipal) × forwardDiscount)
cleanAmount = dirtyAmount − sum(accruedAmount by unpaid period)
per100 = amount × 100 / originalFace
```

A nonzero snapshot-to-settlement interval changes the forward discount. A stale or out-of-range input fails before pricing. The curve consumes continuous zero rates, so a directly quoted par yield requires bootstrapping before using this endpoint.

Under **YIELD**, discount by \((1+y/f)^{-f \tau}\) for nominal annual yield \(y\) and frequency \(f\). \(\tau\) uses Act/365F from settlement to adjusted payment by default. With the **COUPON** yield basis, use the remaining fraction of the current period plus each subsequent contractual fraction. COUPON requires unadjusted payments. Curve-derived yield solves the same dirty-PV equation in log-period-base space. Positive cash flows make the objective decreasing when any exponent is positive. Newton steps use the log-PV residual, fall back to bisection at the bracket boundary and converge against relative PV error. An out-of-range target reports an unavailable yield.

## Sensitivities and demand

The engine shifts all continuous zero knots for a curve scenario, or shifts annual nominal yield for a yield scenario. At a symmetric ±1 bp bump, dirty PV changes translate to DV01, effective duration and convexity. Accrual is fixed to settlement. A single-knot DV01 includes the loadings of both payment and settlement log discounts. Sum-of-buckets reconciliation is approximate for finite bumps, and a front knot can have a negative DV01 when it changes the settlement denominator. An invalid nominal-yield bump returns a scenario error while the base quote and valid scenarios remain usable. If the ±1 bp bracket crosses the compounding floor, the symmetric risk measures are unavailable and carry a reason.

For assumed demand, quantity at clean price \(P\) is \(Q_0(P/P_0)^{-\epsilon}\). For observed pairs, BondForge fits a centered linear regression of log quantity against log price. The reported signed elasticity is its slope. The fit requires five to 100 positive observations, sufficient log-price variation and a nonpositive slope in the supported range. The quote reports R², the classical slope standard error and whether the quote or shocked price lies outside the observation range. The reference price and quantity are geometric sample means, and predictions are conditional on the fitted curve. Observational prices and quantities can move together because of news, supply shifts or trading conditions. A fitted slope alone cannot establish causal demand.

## Runtime and consistency

| Layer | Responsibility |
| --- | --- |
| `model.py` | Strict JSON numbers, typed immutable terms, canonical identities, optional demand fit |
| `schedule.py` | Anchored dates, day count, coupon entitlement and prepared settlement data |
| `pricing.py` | Discount compilation, NPV, yield inversion, sensitivities and digest verification |
| `server.py` / CLI | Adapters around the same core. HTTP caps payloads at 2 MiB and active workers at 12. |
| `static/` | Workbench and HTTP contract. The UI edits and displays quotes computed by Python. |

The valuation arithmetic runs in an explicit 42-digit half-even decimal context. Monetary values ordinarily use eight decimal places at the JSON edge, with 16 for discount factors and 14 for curve-derived nominal yield. Yield-mode quotes preserve additional supplied rate digits when needed. Values with more than 42 integer places use compact scientific notation. A table of separately rounded cash-flow PVs can differ from the rounded aggregate by the sum of the rounding bounds.

The workbench calls a single Python process. Schedule, settlement and curve compilation use bounded LRUs keyed by immutable values with the full calendar and market state. Computation is pure. A concurrent cache miss can compute a key twice with the same result. Batch parses valid shared market, calendar and pricing values once, while row overrides and errors preserve original order. SHA-256 receipts identify the canonical request and verify the emitted quote. A versioned replay path retains the 1.0.0 solver and decimal presentation for existing receipts. Signing and access control would be separate deployment concerns.

For a higher-load environment, run stateless pricing workers over horizontally partitioned quote batches and resolve snapshots by immutable content identity. Route independent portfolio shards concurrently with backpressure and preserve caller order when merging. Persist full quotes and replay versions when an audit retention policy calls for it. Measure p95 and p99 with representative cold, hot and invalid input mixes before setting an SLA.

## Scope

Fixed-rate cash flows and caller-provided holidays form the supported instrument contract. Callable, puttable, floating-rate and inflation-linked instruments need cash-flow or option models beyond this evaluator. Curves are supplied as dated zero rates, and funding and credit are represented by one curve plus an explicit constant spread. Production feeds, clean/dirty conventions that differ by market, authenticated access, signed attestations and persistence are integration work. The validation report measures local synthetic workloads and compares prices to independent annuity and zero-curve calculations.

## References

- Day-count definitions and nominal schedule construction. [OpenGamma Strata day counts](https://strata.opengamma.io/day_counts/) and [OpenGamma Strata schedules](https://strata.opengamma.io/schedules/)
- Published coupon pricing fixture. [Microsoft PRICE function](https://support.microsoft.com/en-us/excel/functions/price-function)
