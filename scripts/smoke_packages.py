"""Install the built packages into empty folders and use them against a live server, the way a stranger would.

Usage: uv run python scripts/smoke_packages.py DIST_DIR
DIST_DIR must hold ledgerhound-X.Y.Z-py3-none-any.whl and ledgerhound-client-X.Y.Z.tgz (from `uv build` and `npm pack`).
"""

from __future__ import annotations

import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.request
from pathlib import Path


def run(*cmd: str, cwd: Path | None = None) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


def main(dist: Path) -> int:
    wheels, tarballs = sorted(dist.glob("ledgerhound-*-py3-none-any.whl")), sorted(dist.glob("ledgerhound-client-*.tgz"))
    if len(wheels) != 1 or len(tarballs) != 1:
        raise SystemExit(f"Expected one wheel and one npm tarball in {dist}, found {[p.name for p in dist.iterdir()]}")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        py_dir, ts_dir = tmp / "py", tmp / "ts"
        py_dir.mkdir()
        ts_dir.mkdir()
        run("uv", "venv", "-q", "-p", "3.12", cwd=py_dir)
        python = py_dir / ".venv" / "bin" / "python"
        # --python: under `uv run`, a bare `uv pip install` would target the project's own environment.
        run("uv", "pip", "install", "-q", "--python", str(python), str(wheels[0].resolve()), cwd=py_dir)
        run("npm", "init", "-y", cwd=ts_dir)
        run("npm", "install", "--no-audit", "--no-fund", str(tarballs[0].resolve()), cwd=ts_dir)

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        server = subprocess.Popen([str(python), "-m", "ledgerhound.api", "serve", "--port", str(port)], cwd=py_dir,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(url + "/v1/health", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                raise SystemExit("The installed server didn't start.")
            page = urllib.request.urlopen(url + "/", timeout=5).read().decode()
            assert "<title>Ledgerhound</title>" in page, "web app not served from the installed package"

            py = run(str(python), "-c", textwrap.dedent(f"""
                from ledgerhound.client import Ledgerhound
                with Ledgerhound("{url}") as lh:
                    ds = lh.create_sample_dataset(seed=42)
                    print(lh.health().version, ds.transaction_count, len(lh.findings(ds.dataset_id)))
            """), cwd=tmp).split()
            (ts_dir / "t.mjs").write_text(textwrap.dedent(f"""
                import {{ Ledgerhound, VERSION }} from "ledgerhound-client";
                const lh = new Ledgerhound({{ baseUrl: "{url}" }});
                const ds = await lh.createSampleDataset({{ seed: 42 }});
                console.log(VERSION, ds.transaction_count, (await lh.findings(ds.dataset_id)).length);
            """), encoding="utf-8")
            ts = run("node", "t.mjs", cwd=ts_dir).split()
        finally:
            server.terminate()
            server.wait(timeout=10)
    print(f"Installed wheel:  server and Python SDK {py[0]}, {py[1]} transactions, {py[2]} findings")
    print(f"Installed npm:    TypeScript SDK {ts[0]}, {ts[1]} transactions, {ts[2]} findings")
    if py != ts:
        print("Package smoke test: FAIL. The installed packages disagree.")
        return 1
    print("Package smoke test: PASS.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    sys.exit(main(Path(sys.argv[1])))
