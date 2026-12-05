"""Reproduce the cold/warm batch-kernel comparison on equivalent quotes."""

import argparse
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import platform
import random
import statistics
import time
import tracemalloc

from bondforge import VERSION
from bondforge.model import Request, digest, json_load
from bondforge.pricing import compile_curve, curve_for, quote_request
from bondforge.schedule import prepare, schedule
from bondforge.server import EXAMPLES


def clear_caches():
    for fn in (compile_curve, curve_for, prepare, schedule):
        fn.cache_clear()


def make_corpus():
    template = json_load((EXAMPLES / "fixed.json").read_text(encoding="utf-8"))
    rng = random.Random(406)
    corpus = []
    for i in range(64):
        request = deepcopy(template)
        bond = request["bond"]
        bond["id"] = f"BENCH-{i:03}"
        bond["face"] = str(rng.randint(1, 50) * 100000)
        bond["couponRate"] = str(Decimal(rng.randint(450, 1250)) / 10000)
        bond["frequency"] = (1, 2, 4)[i % 3]
        bond["maturityDate"] = f"{2028 + i % 4}-12-03"
        settled = date.fromisoformat("2026-12-04") + timedelta(days=i % 4)
        request["settlementDate"] = max(settled, date(2026, 12, 4)).isoformat()
        if settled.weekday() >= 5:
            request["settlementDate"] = "2026-12-07"
        request["pricing"] = {"zSpreadBps": str(rng.randint(55, 260)), "keyRates": False}
        corpus.append(Request.parse(request))
    return tuple(corpus)


def run(corpus, count, cold):
    elapsed = []
    output = []
    wall = time.perf_counter_ns()
    for i in range(count):
        if cold:
            clear_caches()
        started = time.perf_counter_ns()
        row = quote_request(corpus[i % len(corpus)], full=False)
        elapsed.append(time.perf_counter_ns() - started)
        output.append(row)
    span = (time.perf_counter_ns() - wall) / 1e9
    percentiles = sorted(elapsed)
    return {"count": count, "elapsedSeconds": round(span, 6), "quotesPerSecond": round(count / span, 2),
            "p50Ms": round(statistics.median(percentiles) / 1e6, 6),
            "p95Ms": round(percentiles[(count * 95 + 99) // 100 - 1] / 1e6, 6),
            "p99Ms": round(percentiles[(count * 99 + 99) // 100 - 1] / 1e6, 6),
            "resultDigest": digest(output)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--count", type=int, default=12000)
    p.add_argument("--output", type=Path)
    p.add_argument("--memory", action="store_true", help="also trace cache allocations outside timing")
    args = p.parse_args()
    if not 64 <= args.count <= 100000:
        p.error("count must be 64 to 100000")
    corpus = make_corpus()
    # A common verification corpus isolates cache semantics from performance reporting.
    cold = run(corpus, args.count, True)
    for request in corpus:
        quote_request(request, full=False)
    warm = run(corpus, args.count, False)
    assert cold["resultDigest"] == warm["resultDigest"], "caches changed published results"
    info = {"engineVersion": VERSION, "python": platform.python_version(), "machine": platform.machine(),
            "platform": platform.system(), "seed": 406, "corpusSize": len(corpus),
            "method": "Single process, one thread, validated in-process base quotes. Cold clears caches before every quote. Warm primes all terms.",
            "cold": cold, "warm": warm, "speedup": round(warm["quotesPerSecond"] / cold["quotesPerSecond"], 2)}
    if args.memory:
        clear_caches()
        tracemalloc.start()
        for request in corpus:
            quote_request(request, full=False)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        info["warmupPeakPythonBytes"] = peak
    import json
    rendered = json.dumps(info, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")


if __name__ == "__main__":
    main()
