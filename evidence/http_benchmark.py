"""Measure loopback HTTP including JSON parsing and responses."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.client import HTTPConnection
import json
from pathlib import Path
import statistics
from threading import Thread
from time import perf_counter

from bondforge.server import EXAMPLES, Server


def run(port, endpoint, body):
    client = HTTPConnection("127.0.0.1", port, timeout=15)
    start = perf_counter()
    try:
        client.request("POST", endpoint, body, {"Content-Type": "application/json"})
        response = client.getresponse()
        data = response.read()
        if response.status != 200:
            raise RuntimeError(f"Unexpected HTTP {response.status}: {data[:200]}")
        return (perf_counter() - start) * 1000, json.loads(data)
    finally:
        client.close()


def aggregate(times):
    ordered = sorted(times)
    return {"medianMs": round(statistics.median(ordered), 4),
            "p95Ms": round(ordered[(len(ordered) * 95 + 99) // 100 - 1], 4)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    base = json.loads((EXAMPLES / "fixed.json").read_text(encoding="utf-8"))
    group = {key: base[key] for key in ("market", "calendar")}
    group["pricing"] = {"zSpreadBps": "112", "keyRates": False}
    group["quotes"] = []
    for i in range(100):
        item = deepcopy(base["bond"])
        item["id"] = f"HTTP-{i}"
        item["face"] = str(1_000_000 + i * 10_000)
        group["quotes"].append({"bond": item})
    batch_payload = json.dumps(group).encode()
    full_payload = json.dumps(base).encode()
    with Server(("127.0.0.1", 0)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_port
            run(port, "/api/v1/batch", batch_payload)
            run(port, "/api/v1/quote", full_payload)
            batch_times = []
            full_times = []
            for _ in range(24):
                elapsed, result = run(port, "/api/v1/batch", batch_payload)
                assert result["accepted"] == 100 and not result["rejected"]
                batch_times.append(elapsed)
            for _ in range(40):
                elapsed, result = run(port, "/api/v1/quote", full_payload)
                assert result["risk"]["keyRates"] and result["audit"]["resultDigest"]
                full_times.append(elapsed)
            with ThreadPoolExecutor(max_workers=4) as pool:
                concurrent = list(pool.map(lambda _: run(port, "/api/v1/quote", full_payload)[1], range(32)))
            assert len({q["audit"]["resultDigest"] for q in concurrent}) == 1
        finally:
            server.shutdown()
            thread.join()
    result = {"method": "Sequential warm loopback HTTP, open connection per request, local client and server, includes full JSON transport.",
              "batches": {"requests": len(batch_times), "rowsPerRequest": 100, **aggregate(batch_times),
                          "aggregateQuotesPerSecond": round(len(batch_times) * 100 / (sum(batch_times) / 1000), 2)},
              "fullQuotes": {"requests": len(full_times), **aggregate(full_times)},
              "concurrentReproducibility": {"quotes": len(concurrent), "concurrency": 4, "distinctDigests": 1}}
    output = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    print(output, end="")


if __name__ == "__main__":
    main()
