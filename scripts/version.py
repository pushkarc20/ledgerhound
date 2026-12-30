"""One version for everything: the API spec, the Python package and SDK, and the TypeScript SDK.

Usage:
  uv run python scripts/version.py check          # exit 1 if any place disagrees with pyproject.toml
  uv run python scripts/version.py bump 0.2.0     # write the version everywhere and regenerate derived files

pyproject.toml is the source of truth. Places that must match it:
  uv.lock, docs/openapi.json (info.version), sdks/typescript/package.json, package-lock.json, and the
  TypeScript SDK's VERSION constant. The Python SDK reads the installed package version, so it can't drift.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TS = ROOT / "sdks" / "typescript"
SEMVER = re.compile(r"\d+\.\d+\.\d+")


def source_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def found_versions() -> dict[str, str | None]:
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    m_lock = re.search(r'\[\[package\]\]\nname = "ledgerhound"\nversion = "([^"]+)"', lock)
    pkg_lock = json.loads((TS / "package-lock.json").read_text(encoding="utf-8"))
    m_ts = re.search(r'export const VERSION = "([^"]+)";', (TS / "src" / "index.ts").read_text(encoding="utf-8"))
    return {
        "pyproject.toml": source_version(),
        "uv.lock": m_lock[1] if m_lock else None,
        "docs/openapi.json": json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))["info"]["version"],
        "sdks/typescript/package.json": json.loads((TS / "package.json").read_text(encoding="utf-8"))["version"],
        "sdks/typescript/package-lock.json": pkg_lock["version"],
        "sdks/typescript/package-lock.json (root package)": pkg_lock["packages"][""]["version"],
        "sdks/typescript/src/index.ts VERSION": m_ts[1] if m_ts else None,
    }


def check() -> int:
    want = source_version()
    bad = {k: v for k, v in found_versions().items() if v != want}
    if not bad:
        print(f"Version {want} everywhere.")
        return 0
    for k, v in bad.items():
        print(f"  {k}: {v} (expected {want})")
    print("Run: uv run python scripts/version.py bump " + want)
    return 1


def _sub(path: Path, pattern: str, repl: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(pattern, repl, text, count=count, flags=re.M)
    if n == 0:
        raise SystemExit(f"Couldn't find the version in {path.relative_to(ROOT)}")
    path.write_text(new, encoding="utf-8")


def _run(*cmd: str, cwd: Path = ROOT) -> None:
    print("  $ " + " ".join(cmd))
    subprocess.run(cmd, cwd=cwd, check=True)


def bump(new: str) -> int:
    if not SEMVER.fullmatch(new):
        raise SystemExit(f"Use MAJOR.MINOR.PATCH, e.g. 0.2.0 (got {new!r})")
    old = source_version()
    print(f"Bumping {old} -> {new}")
    _sub(ROOT / "pyproject.toml", r'^version = "[^"]+"', f'version = "{new}"')
    for name in ("package.json", "package-lock.json"):
        p = TS / name
        data = json.loads(p.read_text(encoding="utf-8"))
        data["version"] = new
        if name == "package-lock.json":
            data["packages"][""]["version"] = new
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    _sub(TS / "src" / "index.ts", r'^export const VERSION = "[^"]+";', f'export const VERSION = "{new}";')
    _run("uv", "lock")
    _run("uv", "sync")
    _run("uv", "run", "python", "-m", "ledgerhound.api", "openapi")  # info.version comes from the installed package
    _run("uv", "run", "datamodel-codegen")
    if (TS / "node_modules").exists():
        _run("npm", "run", "generate", cwd=TS)
    print("Done. Next: add a section for this version to CHANGELOG.md, then commit.")
    return check()


def main(argv: list[str]) -> int:
    if argv[:1] == ["check"]:
        return check()
    if len(argv) == 2 and argv[0] == "bump":
        return bump(argv[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
