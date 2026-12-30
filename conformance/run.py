"""Run the same scenario through both SDKs against a live local server and require identical transcripts.

Usage (from the repo root, after `cd sdks/typescript && npm ci && npm run build`):
  uv run python conformance/run.py
"""

from __future__ import annotations

import difflib
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url: str, seconds: float = 20) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            urllib.request.urlopen(url + "/v1/health", timeout=1)
            return
        except OSError:
            time.sleep(0.2)
    raise SystemExit(f"Server did not start at {url}")


def main() -> int:
    if not (ROOT / "sdks" / "typescript" / "dist" / "index.js").exists():
        print("Build the TypeScript SDK first: cd sdks/typescript && npm ci && npm run build", file=sys.stderr)
        return 2
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([sys.executable, "-m", "ledgerhound.api", "serve", "--port", str(port)],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(url)
        py = subprocess.run([sys.executable, str(ROOT / "conformance" / "python_client.py"), url],
                            capture_output=True, text=True, check=True).stdout
        ts = subprocess.run(["node", str(ROOT / "conformance" / "ts_client.mjs"), url],
                            capture_output=True, text=True, check=True).stdout
    finally:
        server.terminate()
        server.wait(timeout=10)
    if py == ts:
        print(py)
        print("Conformance: PASS. Python and TypeScript SDKs produced identical transcripts.")
        return 0
    print("".join(difflib.unified_diff(py.splitlines(True), ts.splitlines(True), "python", "typescript")))
    print("Conformance: FAIL. The SDKs disagree.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
