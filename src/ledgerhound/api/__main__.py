"""python -m ledgerhound.api serve [--port 8000] | openapi [--out docs/openapi.json]"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..agent import is_local_host
from .app import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.api")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="run the local API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    spec = sub.add_parser("openapi", help="write the OpenAPI spec")
    spec.add_argument("--out", type=Path, default=Path("docs/openapi.json"))
    args = parser.parse_args(argv)

    if args.cmd == "openapi":
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(create_app().openapi(), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
        return

    if not is_local_host(args.host):
        raise SystemExit("Ledgerhound's API only listens on this machine (127.0.0.1 or localhost). It is not designed to be exposed to a network.")
    import uvicorn

    print(f"Ledgerhound API: http://{args.host}:{args.port}   interactive docs: http://{args.host}:{args.port}/docs   (local only, Ctrl+C to stop)")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
