Submission Header: Problem 1 — High-Precision Bond Pricing Engine

Candidate Name: Kumar Rishav

Institution & Roll Identifier: VIT Bhopal University | 23BCE10178

GitHub Repository Link: https://github.com/7Janer/yubi-challenge-bondforge

Target Commit Hash: 6eb1348

## 1. Problem Definition

Price fixed-rate bullets, zero-coupon bonds and amortizers from dated market data and contractual terms. The engine must distinguish accrual dates, adjusted payment dates and buyer entitlement while producing repeatable prices, rate risk and a conditional estimate of price elasticity.

## 2. Solution Approach with usecase

Compile fixed cash flows from the term sheet and calendar. Discount entitled flows from settlement using a ratio of log-interpolated discount factors and an optional spread. Compute dirty PV, accrued interest and clean price with 42-digit Decimal arithmetic. The supplied amortizer settles ex-coupon. The buyer receives zero coupon and INR 200,000 principal on the upcoming payment, with accrued interest of −0.06762295 per 100. The default long-first fixture demonstrates two Act/Act ICMA reference periods within one coupon.

## 3. User Interface Design wherever applicable

The local workbench shows clean and dirty prices, an expandable cash-flow trace, a shock slider, rate sensitivity and fitted demand. It imports and exports replay receipts. All five fixtures ran in Chromium, with viewport checks at 375, 768 and 1440 px. The demand inputs are synthetic. Fit diagnostics and out-of-sample flags appear with the forecast.

## 4. System Architecture & Technical Approach

An immutable request holds bond terms, calendar and market snapshot. The schedule layer resolves dates and entitlement. The valuation layer prices those flows and derives sensitivities and nominal yield. The CLI, HTTP workbench and batch adapter share the same core. Bounded caches reuse schedules and discount factors. SHA-256 receipts bind canonical inputs, engine version and output, so a reviewer can reprice a saved quote and detect a changed field.

## 5. Invariants, Concurrency & Edge Conditions

At full precision, dirty equals clean plus accrued. Scheduled principal sums to original face. Paid or detached coupons stay outside buyer PV, with principal checked independently. Stale, wrong-currency or inadequate curves return explicit errors. Batch preserves order and isolates invalid rows. Fixtures exercise long stubs, leap dates, negative yields, ex-coupon amortization, malformed and adversarial inputs, and prior receipts. Thirty-two identical HTTP requests at concurrency four produced one result digest.

## 6. Empirical Benchmarks & Performance Metrics

On CPython 3.12.16, Linux x86-64, one local process priced 12,000 base quotes over 64 seeded inputs. The cache-cleared kernel measured 2,627 quotes/s and the warmed kernel 46,590 quotes/s. Their digests matched. Loopback HTTP batches of 100 reached 11,439 quotes/s over 24 requests. Full quote p95 was 6.21 ms over 40 calls. Kernel timing excludes HTTP and full reports. All 51 automated checks and 384 independent pricing cases passed. See [raw evidence](evidence/README.md).

## 7. Trade-Off Analysis & Scalability Limits

Decimal arithmetic and detailed receipts trade CPU and response size for transparency and precision. At 120,000 base quotes, linear extrapolation from the local run gives about 46 seconds with caches cleared and 2.6 seconds warmed. Cache misses spend CPU on schedule and Decimal discounting. Full quotes add yield inversion and serialization. The 200-row request cap requires at least 600 batches for 120,000 rows. Partition independent rows across processes with bounded queues and immutable snapshot references. Preserve row order at the merge, and measure tail latency against varying cache-hit rates. Floating-rate cash flows, embedded options and curve bootstrapping are outside this fixed-cash-flow scope.

## 8. AI Assistance Audit Log (Mandatory)

OpenAI ChatGPT/Codex assisted implementation, independent checks and documentation. FFmpeg flite synthesized the optional demo narration. The initial AI-generated yield solver stopped at an absolute PV tolerance, which returned the wrong yield for a deeply discounted zero-coupon fixture. The regression uses a 60-year bond and a closed-form nominal yield. A bracketed log-PV step and relative stopping criterion fixed the error. The test now checks the solved rate against the analytic value.
