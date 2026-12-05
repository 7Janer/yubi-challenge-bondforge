"""Run the local workbench or price and replay JSON documents without HTTP."""

import argparse
import json
from pathlib import Path
import sys

from . import VERSION
from .model import InputError, json_load
from .pricing import batch, quote, replay
from .server import serve


def main():
    parser = argparse.ArgumentParser(prog="python -m bondforge")
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="command", required=True)
    web = sub.add_parser("serve", help="serve the local workbench")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", default=8000, type=int)
    for name, help_text in [("quote", "price one bond"), ("batch", "price an ordered batch"), ("replay", "verify a quote receipt")]:
        cli = sub.add_parser(name, help=help_text)
        cli.add_argument("input", help="JSON path or - for stdin")
        cli.add_argument("-o", "--output", help="write UTF-8 JSON to this path")
    args = parser.parse_args()
    if args.command == "serve":
        serve(args.host, args.port)
        return 0
    try:
        raw = sys.stdin.buffer.read().decode("utf-8-sig") if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        result = {"quote": quote, "batch": batch, "replay": replay}[args.command](json_load(raw))
        output = json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False) + "\n"
        if args.output:
            Path(args.output).write_text(output, encoding="utf-8")
        else:
            print(output, end="")
        return 1 if args.command == "replay" and not result["verified"] else 0
    except (OSError, UnicodeError, InputError) as exc:
        detail = exc.detail if isinstance(exc, InputError) else {"code": "FILE_ERROR", "message": str(exc)}
        print(json.dumps({"error": detail}, ensure_ascii=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
