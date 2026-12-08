"""python -m ledgerhound.tools list | call FILE TOOL [JSON_ARGS]"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .core import AnalysisContext, call_tool, definitions


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ledgerhound.tools", description="Inspect and call Ledgerhound tools locally.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="print tool definitions exactly as the model sees them")
    call = sub.add_parser("call", help="call one tool on a CSV")
    call.add_argument("csv", type=Path)
    call.add_argument("tool")
    call.add_argument("args", nargs="?", default="{}", help='JSON object, e.g. \'{"kind": "spike"}\'')
    args = parser.parse_args(argv)

    if args.cmd == "list":
        print(json.dumps(definitions(), indent=2))
        return
    try:
        tool_args = json.loads(args.args)
    except json.JSONDecodeError:
        raise SystemExit('args must be JSON, e.g. \'{"kind": "spike"}\'') from None
    result = call_tool(AnalysisContext.from_csv(args.csv), args.tool, tool_args)
    print(json.dumps(json.loads(result.to_json()), indent=2))


if __name__ == "__main__":
    main()
