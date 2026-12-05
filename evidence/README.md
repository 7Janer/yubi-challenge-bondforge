# Evidence pack

| File | Evidence |
| --- | --- |
| [test-run.txt](test-run.txt) | Automated convention, pricing, replay, HTTP and fresh-process checks. |
| [reference-result.json](reference-result.json) | Independent checks on 256 regular annuities and 128 zero-curve cases, with three shock prices per curve. |
| [benchmark-result.json](benchmark-result.json) | Cold versus warm comparison on the same 12,000 ordered base quotes. |
| [http-result.json](http-result.json) | Loopback full quote latency, batch throughput and concurrent digest consistency. |
| [receipts/](receipts/) | Exported quote JSON for each example. |
| [batch-result.json](batch-result.json) | Three accepted instruments and one ordered currency rejection. |
| [ui-smoke.txt](ui-smoke.txt) | JavaScript DOM harness with real HTTP endpoints. Run with Node.js 20 or newer. |
| [browser-verification.json](browser-verification.json) | Chromium verification of the five fixtures, receipt workflow and three viewport widths. |
| [replay-results.json](replay-results.json) | Current and prior-release replay confirmations, plus a tampered receipt check. |

Rerun from the project root:

```text
python -m unittest discover -s tests -v
python -m evidence.reference_check --output evidence/reference-result.json
python -m evidence.benchmark --count 12000 --memory --output evidence/benchmark-result.json
python -m evidence.http_benchmark --output evidence/http-result.json
python -m bondforge replay evidence/receipts/long-first.json
node evidence/ui-smoke.mjs
```

The cold comparison clears caches before each quote. The warm comparison prepares the 64-input corpus outside the timed sample. Both quote-kernel measurements start with parsed inputs, and both use identical quote arithmetic and serialization fields. Warm memory is traced separately. The HTTP measurement uses a local kernel and a new loopback connection per request. Full quotes include yield inversion, risk, scenarios, demand data when configured and audit creation. Absolute timing depends on host, cache hit rate, batch size and instrument mix.
