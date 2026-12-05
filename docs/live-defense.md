# Live engineering defense

## Opening

“BondForge takes a fixed-income term sheet and a versioned zero curve and emits a reproducible settlement value. I’ll show a long first coupon split across two Act/Act ICMA reference periods, then an ex-coupon payment where the coupon disappears while 200,000 of principal remains payable. The same pricing core powers the full quote and the fast batch endpoint.”

Use first person for the engineering choices you can explain from the code. The demonstration video uses synthesized narration. You can present the same flow using the locally running workbench.

## Four-minute demonstration

| Time | Action | Evidence to point to |
| --- | --- | --- |
| 0:00–0:45 | Open the app in the default long first coupon fixture. Expand the first payment. | Accrual end 31 March 2027 and payment 30 March. Two reference periods. Clean 99.87634199 and accrued 4.71311475. |
| 0:45–1:30 | Select **Ex-coupon amortizer**. Expand payment 7 December 2026. | 2 December cutoff, 4 December settlement and zero entitled coupon. Principal 200,000 remains. Accrued is negative. |
| 1:30–2:15 | Return to long-first. Move the rates slider from 0 to +100 bp. | Clean price falls. The hypothetical quantity grows. Seven synthetic observations fit elasticity −1.34570839 with R² 0.99805790. |
| 2:15–3:00 | Select the published Excel fixture. Verify and download a quote. | Clean 94.63436162, published display 94.63. The quote ID identifies canonical inputs. The result digest verifies contents. |
| 3:00–4:00 | Show `evidence/` and the batch response. | One bad instrument produces a row-level error. Point to fresh- and warm-cache measurements and the independent HTTP result. |

Fallback chain if screen sharing the browser is inconvenient:

```text
python -m bondforge quote examples/ex-coupon.json -o ex-coupon-quote.json
python -m bondforge replay ex-coupon-quote.json
python -m bondforge batch examples/batch.json
```

## Questions to rehearse

**How do you know the price is right?** The published coupon example displays 94.63, which BondForge matches. An analytic annuity formula checks 256 seeded regular instruments. An independent zero-curve calculation verifies 128 more instruments with three shocks each and an analytic yield. Targeted tests isolate stub denominators, February day counts, ex-coupon cutoffs and partial amortization.

**Why have an unadjusted date and a payment date?** The accrual contract determines the amount. The actual payment date controls ownership cutoff and the discount exponent. One date field confuses those decisions when a holiday shifts payment.

**Why can accrued interest go negative?** The seller keeps the imminent coupon in the ex-coupon window. Deducting the entire coupon from elapsed accrued produces a negative accrued amount. The principal entitlement is evaluated independently.

**What is the exact curve interpolation?** Interpolate log discount factors. Price future payments using the ratio of their discount factor to the settlement discount factor, then apply the settlement-relative Z-spread. The interpolation stays in log space to retain positive discount factors on exponentiation.

**Does DV01 use clean or dirty prices?** Duration and convexity divide by dirty PV. For the same settlement and terms, accrued interest does not change when the curve shifts. Clean and dirty prices therefore have the same absolute sensitivity.

**How do you get yield from a curve price?** Solve the coupon cash-flow equation against dirty PV. The search variable is the log of the periodic yield multiplier. With positive future cash flows, PV decreases monotonically. Bracketed Newton steps use a log-PV residual and a relative error threshold. This preserves convergence for deeply discounted bonds.

**What happens when a requested shock violates the yield formula?** The base price survives. That shock has a row-level error and the valid scenarios still price. If one of the mandatory ±1 bp bumps fails, the rate risk panel shows why symmetric sensitivities are unavailable.

**Which parts are cached?** Pure intermediate data. Schedule depends on terms and calendar. Entitlement adds settlement and yield basis. Compiled factors add the curve snapshot, payment dates and spread. Ordered batch results are recomputed from these pieces, so cache hits change execution time alone.

**What does the benchmark measure?** The kernel number is a single-thread local base quote timing on 64 repeated shapes with validated inputs. Each cold invocation clears all caches and each warm path reuses those inputs. A separate loopback HTTP run includes JSON parsing and report generation. The results are workload measurements, with no production SLA inferred.

**How do you detect corrupted output?** Reprice the canonical request. Compare the regenerated audit block and hash the supplied quote fields. Change the accrued amount in a saved quote and run replay to observe a mismatch. A trusted signature or server-side audit store would be needed to prove origin.

**Can a demand slope predict the market?** It is a conditional constant-elasticity fit or an explicit assumed sensitivity. The example observations are synthetic. Point out R², the price-range flag and the difference between association and causal demand.

**Why one deployable process?** There is no remote dependency on the valuation path. A modular process keeps the evaluator easy to reason about and rerun. If portfolio concurrency grows, shard the work over stateless workers and share immutable market versions. Durable storage is independent of the pricing calculation.
