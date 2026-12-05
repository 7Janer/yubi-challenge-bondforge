from contextlib import contextmanager
from copy import deepcopy
from http.client import HTTPConnection
import json
import os
import subprocess
import sys
from threading import Thread
import unittest

from bondforge.server import Server
from test_engine import fixture


@contextmanager
def connection(server):
    client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
    try:
        yield client
    finally:
        client.close()


class HttpContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(("127.0.0.1", 0))
        cls.worker = Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.worker.join(timeout=3)
        cls.server.server_close()

    def call(self, verb, path, body=None, headers=None):
        with connection(self.server) as client:
            client.request(verb, path, body, headers or {})
            response = client.getresponse()
            return response.status, response.read()

    def json_call(self, path, value):
        status, payload = self.call("POST", path, json.dumps(value), {"Content-Type": "application/json"})
        return status, json.loads(payload)

    def test_health_and_fixture_index(self):
        self.assertEqual(json.loads(self.call("GET", "/api/v1/health")[1])["status"], "ok")
        items = json.loads(self.call("GET", "/api/v1/examples")[1])
        self.assertEqual({row["id"] for row in items}, {"fixed", "long-first", "ex-coupon", "zero", "excel-price"})

    def test_workbench_assets_available(self):
        for endpoint in ("/", "/app.js", "/style.css", "/favicon.ico", "/openapi.json"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.call("GET", endpoint)[0], 200)

    def test_quote_to_replay_and_tamper(self):
        status, result = self.json_call("/api/v1/quote", fixture("long-first"))
        self.assertEqual(status, 200)
        self.assertTrue(self.json_call("/api/v1/replay", result)[1]["verified"])
        tampered = deepcopy(result)
        tampered["cashFlows"][0]["entitledCoupon"] = "0.00000000"
        self.assertFalse(self.json_call("/api/v1/replay", tampered)[1]["verified"])

    def test_large_numeric_trace_has_a_replayable_http_response(self):
        data = fixture("zero")
        data["bond"].update(issueDate="2026-12-03", maturityDate="2086-12-03",
                            frequency=12, couponRate="0.03", businessDay="UNADJUSTED")
        data["market"]["zeroRates"] = [{"date": "2090-12-03", "rate": "0.06"}]
        data["pricing"] = {"model": "YIELD", "yieldBasis": "COUPON",
                           "yield": "-11.9998999999999999999999", "shockBps": [0]}
        status, result = self.json_call("/api/v1/quote", data)
        self.assertEqual(status, 200)
        self.assertEqual(len(result["cashFlows"]), 720)
        self.assertIn("E+", result["price"]["dirtyPer100"])
        status, verification = self.json_call("/api/v1/replay", result)
        self.assertEqual(status, 200)
        self.assertTrue(verification["verified"])

    def test_api_structured_errors_and_batch(self):
        data = fixture("fixed")
        data["tradeDate"] = "2026-12-09"
        status, result = self.json_call("/api/v1/quote", data)
        self.assertEqual((status, result["error"]["code"]), (422, "STALE_MARKET"))
        status, result = self.json_call("/api/v1/batch", fixture("batch"))
        self.assertEqual((status, result["accepted"], result["rejected"]), (200, 3, 1))
        self.assertEqual(self.call("POST", "/api/v1/quote", "{", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.call("POST", "/api/v1/quote", b"{}", {"Content-Type": "text/plain"})[0], 415)


class CliTests(unittest.TestCase):
    def test_fresh_process_byte_reproducibility(self):
        args = [sys.executable, "-m", "bondforge", "quote", "examples/fixed.json"]
        first = subprocess.check_output(args, env={**os.environ, "PYTHONHASHSEED": "5"})
        second = subprocess.check_output(args, env={**os.environ, "PYTHONHASHSEED": "19"})
        self.assertEqual(first, second)
        ran = subprocess.run([sys.executable, "-m", "bondforge", "replay", "-"],
                             input=first, capture_output=True, check=True)
        self.assertTrue(json.loads(ran.stdout)["verified"])

    def test_cli_failure_exit_status(self):
        ran = subprocess.run([sys.executable, "-m", "bondforge", "quote", "-"],
                             input=b'{"bond":{}}', capture_output=True)
        self.assertEqual(ran.returncode, 2)
        self.assertEqual(json.loads(ran.stderr)["error"]["code"], "MISSING_FIELD")


if __name__ == "__main__":
    unittest.main()
