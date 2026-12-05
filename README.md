# BondForge

**Yubi Engineering Campus Challenge · Problem 1 — High-Precision Bond Pricing Engine**

Kumar Rishav · B.Tech Computer Science and Engineering · VIT Bhopal University

BondForge prices fixed-income instruments against an explicit market snapshot. Every full quote contains the contractual schedule, buyer entitlement, settlement-forward discount factors, sensitivities and a replay receipt. The engine supports fixed coupons, zero coupons and scheduled principal amortization.

**Release 1.1.0** passes 51 automated checks and 384 independent pricing cases. The workbench also passed browser checks at 375, 768 and 1440 px. The downloadable submission package also includes the optional technical report and narrated demo.

## Run the sample end to end

From the repository root, run this command to price the long-first coupon fixture and print a complete quote, including cash flows, risk and the replay receipt.

```powershell
py -3.12 -m bondforge quote examples/long-first.json
```

On macOS or Linux, use `python3` in place of `py -3.12`.

## Run the workbench

Use Python 3.11 or newer. The code and workbench use the standard library and bundled assets.

```powershell
py -3.12 -m bondforge serve
```

Open [the local workbench](http://127.0.0.1:8000). On macOS or Linux, use `python3 -m bondforge serve` from the project root. Use `--port 8001` if port 8000 is occupied.

## 90-second reviewer walkthrough

1. Open the first payment in **Long first coupon**. Act/Act ICMA uses two reference periods. The accrual period ends on 31 March and payment moves to 30 March under the supplied holiday calendar.
2. Pick **Ex-coupon amortizer**. Open the 7 December payment. It has zero coupon entitlement, 200,000 of principal and negative accrued interest.
3. Compare clean prices at 0 and +100 bp on the long-first fixture. Download its JSON and use **Verify saved quote** in the workbench to replay it. Edit a price in a copy to see verification fail.

| Included case | What to inspect |
| --- | --- |
| Long first coupon | Clean **99.87634199** / 100. The first period spans two nominal reference intervals. |
| Ex-coupon amortizer | Coupon **0.00**, principal **200,000.00**, accrued **−0.06762295** / 100. |
| Fixed-rate bullet | Clean/dirty reconciliation and individual curve-knot DV01. |
| Negative-rate zero-coupon | Clean **100.80431325** / 100 with no accrued interest. |
| Published Excel PRICE example | Clean **94.63436162** / 100. The published example displays **94.63**. |

The curve and demand observations are synthetic. The published Excel fixture uses the regular day-15 dates shared by European and NASD 30/360. Consult the technical design for convention coverage. [Microsoft PRICE reference](https://support.microsoft.com/en-us/excel/functions/price-function)

## Quote, replay and batch

```text
python -m bondforge quote examples/long-first.json -o quote.json
python -m bondforge replay quote.json
python -m bondforge batch examples/batch.json
```

The sample batch returns three quotes and a row-level `CURRENCY_MISMATCH`, in request order. The base quote omits the full cash-flow trace, risk report and audit for efficient portfolio valuation. Use full quote when you need those fields. The CLI exits 1 on a replay mismatch and 2 on an invalid input. The replay path also verifies receipts from release 1.0.0.

| HTTP endpoint | Behavior |
| --- | --- |
| `GET /api/v1/health` | Engine version and readiness |
| `GET /api/v1/examples` | Example labels and complete inputs |
| `POST /api/v1/quote` | Full single quote with trace and receipt |
| `POST /api/v1/replay` | Verify the complete exported quote JSON |
| `POST /api/v1/batch` | Up to 200 ordered base quotes with individual validation errors |
| `GET /openapi.json` | OpenAPI contract and full request example |

All POST bodies use `application/json`. Use decimal strings for rates, currency amounts and prices when exchanging data with JavaScript or spreadsheet clients. Annual rates use decimals such as `"0.084"` and spreads or shocks use basis points such as `"112"`. Prices per 100 always normalize to original face, including amortizers.

## Why the result is reproducible

```mermaid
flowchart LR
    I["Term sheet, calendar, snapshot"] --> S["Accrual and buyer entitlement"]
    S --> V["Settlement-forward PV"]
    V --> R["Risk and demand"]
    V --> A["Canonical quote receipt"]
    R --> A
```

- The schedule preserves unadjusted coupon accrual and adjusts payments with a separate business-day rule.
- The curve interpolates log discount factors and divides payment discount factors by the settlement factor. It fails if the snapshot is stale, mismatched or too short.
- Decimal arithmetic uses 42 significant digits. Price responses normally use eight decimal places. Very large values use compact decimal scientific notation.
- Bounded, in-process caches retain immutable schedules, settlement entitlement and compiled factors. Batch pricing validates shared market and calendar data once when valid. Full reports calculate rate shocks and risk on demand.
- Replay combines the original normalized inputs with the engine version, reruns the valuation and compares the supplied output with the recomputed digest.

## Repository layout

The [submission summary](SUBMISSION.md) lists the required evaluation details. Implementation is under `src/bondforge/`, tests are under `tests/`, sample data is under `examples/`, and repeatable checks are under `evidence/`. The Dockerfile pins the official Python 3.12.16 slim image by digest. [Docker Hub image details](https://hub.docker.com/layers/library/python/3.12-slim)

## Reproduce the evidence

```text
python -m unittest discover -s tests -v
python -m evidence.reference_check
python -m evidence.benchmark --count 12000 --memory
python -m evidence.http_benchmark
```

The checked-in evidence includes automated tests, independent annuity and zero-curve checks, raw in-process and loopback HTTP performance, and example quote receipts. See [evidence/README.md](evidence/README.md).

| Reviewer material | Location |
| --- | --- |
| Architecture, equations and convention contract | [Technical design](docs/technical-design.md) |
| Demonstration order and likely defense questions | [Live defense](docs/live-defense.md) |
| Coordinator submission details | [Submission notes](docs/submission.md) |
| Raw measurements and receipts | [Evidence pack](evidence/README.md) |

For a local container run:

```text
docker build -t bondforge .
docker run --rm -p 127.0.0.1:8000:8000 bondforge
```

The server is a local reviewer adapter. Production integration would use authenticated ingress, managed market and reference data, and durable versioned quote storage.
