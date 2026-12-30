"""Compare two OpenAPI specs and report changes that would break existing callers.

Usage:
  uv run python scripts/api_compat.py OLD.json NEW.json           # exit 1 on unacknowledged breaking changes
  uv run python scripts/api_compat.py --against-tag v0.1.0        # OLD = docs/openapi.json at that git tag
  uv run python scripts/api_compat.py --against-latest-tag        # OLD = the newest v* tag (skips if none)

The rules (docs/versioning.md explains them):
  Responses (server -> caller): removing a field, making an always-present field optional, adding a type
    (e.g. null), or changing a success status code breaks callers. Adding a field or an enum value doesn't,
    because SDK users are told to tolerate both; new response enum values are reported as notes.
  Requests (caller -> server): a new required field or parameter, removing a field the server accepted,
    removing a type or enum value, or tightening a limit breaks callers. New optional fields don't.
  Removing an endpoint always breaks.

A breaking change is allowed only when the version signals it (major bump, or minor bump while 0.x) and
CHANGELOG.md has a "### Breaking" section under the new version.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "openapi.json"
METHODS = ("get", "put", "post", "delete", "patch")
LIMITS_LOWER = ("minimum", "exclusiveMinimum", "minLength", "minItems")   # raising these tightens
LIMITS_UPPER = ("maximum", "exclusiveMaximum", "maxLength", "maxItems")   # lowering these tightens


@dataclass
class Report:
    breaking: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class Resolver:
    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec

    def __call__(self, schema: dict[str, Any] | None) -> dict[str, Any]:
        seen = 0
        while schema and "$ref" in schema and seen < 20:
            ref = schema["$ref"]
            node: Any = self.spec
            for part in ref.lstrip("#/").split("/"):
                node = node[part]
            schema, seen = node, seen + 1
        return schema or {}


def _types(s: dict[str, Any], resolve: Resolver) -> set[str]:
    """The set of JSON types a schema allows, flattening anyOf/oneOf (FastAPI writes Optional[X] as anyOf X|null)."""
    s = resolve(s)
    if "anyOf" in s or "oneOf" in s:
        out: set[str] = set()
        for sub in s.get("anyOf", []) + s.get("oneOf", []):
            out |= _types(sub, resolve)
        return out
    t = s.get("type")
    if isinstance(t, list):
        return set(t)
    if t:
        return {t}
    if "properties" in s:
        return {"object"}
    if "enum" in s or "const" in s:
        return {"enum"}
    return {"any"}


def _variant(s: dict[str, Any], resolve: Resolver, want: str) -> dict[str, Any]:
    """The anyOf/oneOf member of a given type (e.g. the object inside Optional[Model]), or the schema itself."""
    s = resolve(s)
    for sub in s.get("anyOf", []) + s.get("oneOf", []):
        sub = resolve(sub)
        if want in _types(sub, resolve):
            return _variant(sub, resolve, want)
    return s


def _enum(s: dict[str, Any], resolve: Resolver) -> set[Any] | None:
    s = resolve(s)
    if "enum" in s:
        return set(s["enum"])
    if "const" in s:
        return {s["const"]}
    vals: set[Any] = set()
    subs = s.get("anyOf", []) + s.get("oneOf", [])
    for sub in subs:
        e = _enum(sub, resolve)
        if e is None and "null" not in _types(sub, resolve):
            return None
        vals |= e or set()
    return vals if subs else None


def compare(old: dict, new: dict, ro: Resolver, rn: Resolver, where: str, direction: str, r: Report, depth: int = 0) -> None:
    if depth > 12:
        return
    told, tnew = _types(old, ro), _types(new, rn)
    if "any" not in told and "any" not in tnew:
        if direction == "response" and tnew - told:
            r.breaking.append(f"{where}: response may now be {sorted(tnew - told)} (was {sorted(told)})")
        if direction == "request" and told - tnew:
            r.breaking.append(f"{where}: request no longer accepts {sorted(told - tnew)}")

    eo, en = _enum(old, ro), _enum(new, rn)
    if eo is not None and en is not None:
        if direction == "request" and eo - en:
            r.breaking.append(f"{where}: request no longer accepts values {sorted(map(str, eo - en))}")
        if direction == "response" and en - eo:
            r.notes.append(f"{where}: response may include new values {sorted(map(str, en - eo))} (callers must tolerate)")

    if direction == "request":
        so, sn = ro(old), rn(new)
        for k in LIMITS_LOWER:
            if k in sn and (k not in so or sn[k] > so[k]):
                r.breaking.append(f"{where}: {k} tightened to {sn[k]} (was {so.get(k, 'none')})")
        for k in LIMITS_UPPER:
            if k in sn and (k not in so or sn[k] < so[k]):
                r.breaking.append(f"{where}: {k} tightened to {sn[k]} (was {so.get(k, 'none')})")

    if "object" in told and "object" in tnew:
        so, sn = _variant(old, ro, "object"), _variant(new, rn, "object")
        po, pn = so.get("properties", {}), sn.get("properties", {})
        qo, qn = set(so.get("required", [])), set(sn.get("required", []))
        for name in sorted(po):
            if name not in pn:
                r.breaking.append(f"{where}.{name}: removed" if direction == "response"
                                  else f"{where}.{name}: no longer accepted in requests")
            else:
                if direction == "response" and name in qo and name not in qn:
                    r.breaking.append(f"{where}.{name}: no longer always present")
                compare(po[name], pn[name], ro, rn, f"{where}.{name}", direction, r, depth + 1)
        for name in sorted(set(pn) - set(po)):
            if direction == "request" and name in qn:
                r.breaking.append(f"{where}.{name}: new required request field")
        if direction == "request":
            for name in sorted((qn - qo) & set(po)):
                r.breaking.append(f"{where}.{name}: now required")
    if "array" in told and "array" in tnew:
        so, sn = _variant(old, ro, "array"), _variant(new, rn, "array")
        compare(so.get("items", {}), sn.get("items", {}), ro, rn, f"{where}[]", direction, r, depth + 1)


def _json_schema(body: dict | None, resolve: Resolver) -> dict | None:
    if not body:
        return None
    body = resolve(body)
    content = body.get("content", {})
    for ctype in ("application/json", "multipart/form-data"):
        if ctype in content:
            return content[ctype].get("schema", {})
    return None


def check(old_spec: dict, new_spec: dict) -> Report:
    r = Report()
    ro, rn = Resolver(old_spec), Resolver(new_spec)
    for path, ops in old_spec.get("paths", {}).items():
        for method in METHODS:
            if method not in ops:
                continue
            op_old = ops[method]
            op_new = new_spec.get("paths", {}).get(path, {}).get(method)
            name = f"{method.upper()} {path}"
            if op_new is None:
                r.breaking.append(f"{name}: endpoint removed")
                continue
            if op_new.get("deprecated") and not op_old.get("deprecated"):
                r.notes.append(f"{name}: newly deprecated")

            # parameters
            p_old = {(p["in"], p["name"]): p for p in map(ro, op_old.get("parameters", []))}
            p_new = {(p["in"], p["name"]): p for p in map(rn, op_new.get("parameters", []))}
            for key, p in p_new.items():
                if p.get("required") and (key not in p_old or not p_old[key].get("required")):
                    r.breaking.append(f"{name}: {key[0]} parameter '{key[1]}' is now required")
            for key, p in p_old.items():
                if key not in p_new:
                    (r.breaking if key[0] == "path" else r.notes).append(f"{name}: {key[0]} parameter '{key[1]}' removed")
                else:
                    compare(p.get("schema", {}), p_new[key].get("schema", {}), ro, rn, f"{name} ?{key[1]}", "request", r)

            # request body
            b_old, b_new = _json_schema(op_old.get("requestBody"), ro), _json_schema(op_new.get("requestBody"), rn)
            if b_new is not None and b_old is None and rn(op_new.get("requestBody", {})).get("required"):
                r.breaking.append(f"{name}: now requires a request body")
            elif b_old is not None and b_new is not None:
                compare(b_old, b_new, ro, rn, f"{name} body", "request", r)

            # success responses
            ok_old = {c for c in op_old.get("responses", {}) if c.startswith("2")}
            ok_new = {c for c in op_new.get("responses", {}) if c.startswith("2")}
            if ok_old and ok_new and not ok_old & ok_new:
                r.breaking.append(f"{name}: success status changed {sorted(ok_old)} -> {sorted(ok_new)}")
            for code in sorted(ok_old & ok_new):
                s_old = _json_schema(op_old["responses"][code], ro)
                s_new = _json_schema(op_new["responses"][code], rn)
                if s_old is not None and s_new is not None:
                    compare(s_old, s_new, ro, rn, f"{name} -> {code}", "response", r)
    return r


# ---------- version + changelog policy ----------

def _parse(v: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v.strip())
    if not m:
        raise SystemExit(f"Not a MAJOR.MINOR.PATCH version: {v!r}")
    return int(m[1]), int(m[2]), int(m[3])


def signals_breaking(old: str, new: str) -> bool:
    (oM, om, _), (nM, nm, _) = _parse(old), _parse(new)
    return nM > oM or (oM == 0 and nM == 0 and nm > om)


def changelog_marks_breaking(changelog: str, version: str) -> bool:
    m = re.search(rf"^## \[{re.escape(version)}\].*?$(.*?)(?=^## \[|\Z)", changelog, flags=re.M | re.S)
    return bool(m and re.search(r"^### Breaking\b", m.group(1), flags=re.M))


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("old", nargs="?", type=Path)
    ap.add_argument("new", nargs="?", type=Path, default=SPEC)
    ap.add_argument("--against-tag")
    ap.add_argument("--against-latest-tag", action="store_true")
    args = ap.parse_args(argv)

    tag = args.against_tag
    if args.against_latest_tag:
        tags = [t for t in _git("tag", "--list", "v*", "--sort=-v:refname").split() if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
        if not tags:
            print("API compatibility: no release tag yet, nothing to compare against. (Skipped.)")
            return 0
        tag = tags[0]
    if tag:
        old_spec, label = json.loads(_git("show", f"{tag}:docs/openapi.json")), tag
    elif args.old:
        old_spec, label = json.loads(args.old.read_text(encoding="utf-8")), str(args.old)
    else:
        ap.error("give OLD and NEW specs, --against-tag, or --against-latest-tag")
    new_spec = json.loads(args.new.read_text(encoding="utf-8"))

    report = check(old_spec, new_spec)
    old_v, new_v = old_spec["info"]["version"], new_spec["info"]["version"]
    print(f"API compatibility: {label} ({old_v}) -> {'working tree' if args.new == SPEC else args.new} ({new_v})")
    for n in report.notes:
        print(f"  note:     {n}")
    for b in report.breaking:
        print(f"  BREAKING: {b}")
    if not report.breaking:
        print("  No breaking changes.")
        return 0
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8") if (ROOT / "CHANGELOG.md").exists() else ""
    if signals_breaking(old_v, new_v) and changelog_marks_breaking(changelog, new_v):
        print(f"  Allowed: version {new_v} signals a breaking release and CHANGELOG.md lists it under Breaking.")
        return 0
    print(f"\n{len(report.breaking)} breaking change(s). Either keep the API compatible, or bump the version "
          f"(minor while 0.x, else major: uv run python scripts/version.py bump X.Y.Z) and describe them under "
          f"'### Breaking' in CHANGELOG.md.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
