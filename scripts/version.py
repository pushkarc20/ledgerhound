"""One version for everything: the API spec, the Python package and SDK, and the TypeScript SDK.

Usage:
  uv run python scripts/version.py check                # exit 1 if any place disagrees with pyproject.toml
  uv run python scripts/version.py bump 0.2.0           # write the version everywhere and regenerate derived files
  uv run python scripts/version.py stamp                # date the current version's CHANGELOG.md section (today)
  uv run python scripts/version.py release-check v0.2.0 # CI: tag, versions, and changelog agree; prints release notes

pyproject.toml is the source of truth. Places that must match it:
  uv.lock, docs/openapi.json (info.version), sdks/typescript/package.json, package-lock.json, and the
  TypeScript SDK's VERSION constant. The Python SDK reads the installed package version, so it can't drift.
"""

from __future__ import annotations

import datetime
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


def check(out=sys.stdout) -> int:
    want = source_version()
    bad = {k: v for k, v in found_versions().items() if v != want}
    if not bad:
        print(f"Version {want} everywhere.", file=out)
        return 0
    for k, v in bad.items():
        print(f"  {k}: {v} (expected {want})", file=out)
    print("Run: uv run python scripts/version.py bump " + want, file=out)
    return 1


CHANGELOG = ROOT / "CHANGELOG.md"


def changelog_section(version: str) -> tuple[str, str] | None:
    """(date text, body) of a version's section, or None if it has none."""
    text = CHANGELOG.read_text(encoding="utf-8")
    m = re.search(rf"^## \[{re.escape(version)}\] - (.+?)$(.*?)(?=^## \[|\Z)", text, flags=re.M | re.S)
    return (m[1].strip(), m[2].strip()) if m else None


def stamp(today: str | None = None) -> int:
    version, today = source_version(), today or datetime.date.today().isoformat()
    text = CHANGELOG.read_text(encoding="utf-8")
    new, n = re.subn(rf"^## \[{re.escape(version)}\] - .*$", f"## [{version}] - {today}", text, count=1, flags=re.M)
    if not n:
        raise SystemExit(f"CHANGELOG.md has no '## [{version}]' section. Add one first.")
    CHANGELOG.write_text(new, encoding="utf-8")
    print(f"CHANGELOG.md: {version} dated {today}.")
    return 0


def release_check(tag: str) -> int:
    """For the release workflow. Problems go to stderr; the release notes go to stdout."""
    version = source_version()
    problems = []
    if tag != f"v{version}":
        problems.append(f"Tag {tag} doesn't match the version in pyproject.toml ({version}). Tag v{version}, or bump first.")
    if check(out=sys.stderr):
        problems.append("Version numbers disagree (see above).")
    section = changelog_section(version)
    if section is None:
        problems.append(f"CHANGELOG.md has no '## [{version}]' section.")
    elif not re.fullmatch(r"\d{4}-\d{2}-\d{2}", section[0]):
        problems.append(f"CHANGELOG.md's {version} section isn't dated ('{section[0]}'). Run: uv run python scripts/version.py stamp")
    elif not section[1]:
        problems.append(f"CHANGELOG.md's {version} section is empty.")
    if problems:
        for p in problems:
            print("  " + p, file=sys.stderr)
        return 1
    print(section[1])
    return 0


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
    if argv[:1] == ["stamp"]:
        return stamp()
    if len(argv) == 2 and argv[0] == "release-check":
        return release_check(argv[1])
    if len(argv) == 2 and argv[0] == "bump":
        return bump(argv[1])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
