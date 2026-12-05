"""Small same-origin HTTP interface for local demos and automated checks."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from . import VERSION
from .model import InputError, json_load
from .pricing import batch, quote, replay

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent
if ROOT.name == "src":
    ROOT = ROOT.parent
STATIC = PACKAGE / "static"
EXAMPLES = ROOT / "examples"
MAX_BODY = 2 * 1024 * 1024
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/favicon.ico": ("favicon.ico", "image/x-icon"),
    "/openapi.json": ("openapi.json", "application/json"),
    "/evidence.json": ("evidence.json", "application/json"),
}
POST_ROUTES = {"/api/v1/quote": quote, "/api/v1/replay": replay, "/api/v1/batch": batch}


def examples():
    index = json.loads((EXAMPLES / "index.json").read_text(encoding="utf-8"))
    return [{**item, "request": json.loads((EXAMPLES / (item["id"] + ".json")).read_text(encoding="utf-8"))}
            for item in index]


class Handler(BaseHTTPRequestHandler):
    server_version = "BondForge"
    sys_version = ""

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def send_bytes(self, status, body, media_type):
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, data):
        raw = json.dumps(data, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
        self.send_bytes(status, raw, "application/json; charset=utf-8")

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/v1/health":
            self.send_json(200, {"status": "ok", "engineVersion": VERSION})
        elif path == "/api/v1/examples":
            self.send_json(200, examples())
        elif path in ASSETS:
            name, media_type = ASSETS[path]
            source = STATIC / name
            if source.is_file():
                self.send_bytes(200, source.read_bytes(), media_type)
            else:
                self.send_json(404, {"error": {"code": "NOT_FOUND", "message": "This resource is unavailable."}})
        else:
            self.send_json(404, {"error": {"code": "NOT_FOUND", "message": "Unknown path."}})

    def do_POST(self):
        route = POST_ROUTES.get(urlsplit(self.path).path)
        if route is None:
            self.send_json(404, {"error": {"code": "NOT_FOUND", "message": "Unknown path."}})
            return
        if self.headers.get_content_type() != "application/json":
            self.send_json(415, {"error": {"code": "MEDIA_TYPE", "message": "Send application/json."}})
            return
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit() or len(length) > 10:
            self.send_json(411, {"error": {"code": "LENGTH_REQUIRED", "message": "Use a valid Content-Length."}})
            return
        length = int(length)
        if length > MAX_BODY:
            self.send_json(413, {"error": {"code": "BODY_LIMIT", "message": "Request limit is 2 MiB."}})
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise InputError("INCOMPLETE_BODY", "The request ended before its declared length.")
            payload = json_load(raw.decode("utf-8"))
            result = route(payload)
        except (UnicodeError, TimeoutError):
            self.send_json(400, {"error": {"code": "INVALID_BODY", "message": "Send a complete UTF-8 JSON body."}})
            return
        except InputError as exc:
            status = 400 if exc.detail["code"] in ("INVALID_JSON", "DUPLICATE_KEY", "INCOMPLETE_BODY") else 422
            self.send_json(status, {"error": exc.detail})
            return
        self.send_json(200, result)


class Server(ThreadingHTTPServer):
    def __init__(self, address, handler=Handler):
        self.workers = BoundedSemaphore(12)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.workers.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.workers.release()


def serve(host, port):
    with Server((host, port)) as server:
        print(f"BondForge v{VERSION} listening at http://{host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
