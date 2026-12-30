"""One version everywhere, a changelog entry for it, and the API compatibility rules."""

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses need the module registered
    spec.loader.exec_module(mod)
    return mod


version = _load("version")
compat = _load("api_compat")
SPEC = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))


def test_one_version_everywhere():
    want = version.source_version()
    assert version.found_versions() == dict.fromkeys(version.found_versions(), want)


def test_changelog_has_a_section_for_the_current_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{version.source_version()}]" in changelog


def test_the_spec_is_compatible_with_itself():
    r = compat.check(SPEC, SPEC)
    assert r.breaking == [] and r.notes == []


# ---------- rules, on mutated copies of the real spec ----------

def _mutate(fn):
    new = copy.deepcopy(SPEC)
    fn(new)
    return compat.check(SPEC, new)


def _schemas(s):
    return s["components"]["schemas"]


def test_removing_a_response_field_breaks():
    r = _mutate(lambda s: _schemas(s)["DatasetInfo"]["properties"].pop("first_date"))
    assert any("first_date: removed" in b for b in r.breaking)


def test_making_a_response_field_optional_breaks():
    r = _mutate(lambda s: _schemas(s)["DatasetInfo"]["required"].remove("first_date"))
    assert any("first_date: no longer always present" in b for b in r.breaking)


def test_making_a_response_field_nullable_breaks():
    def f(s):
        p = _schemas(s)["DatasetInfo"]["properties"]
        p["transaction_count"] = {"anyOf": [p["transaction_count"], {"type": "null"}]}
    assert any("transaction_count: response may now be ['null']" in b for b in _mutate(f).breaking)


def test_adding_a_response_field_is_fine():
    r = _mutate(lambda s: _schemas(s)["DatasetInfo"]["properties"].update(region={"type": "string"}))
    assert r.breaking == []


def test_a_new_response_enum_value_is_a_note_not_a_break():
    r = _mutate(lambda s: _schemas(s)["FindingView"]["properties"]["kind"]["enum"].append("annual_plan"))
    assert r.breaking == [] and any("annual_plan" in n for n in r.notes)


def test_a_new_required_request_field_breaks():
    def f(s):
        req = _schemas(s)["AgentRunRequest"]
        req["properties"]["locale"] = {"type": "string"}
        req["required"].append("locale")
    assert any("locale: new required request field" in b for b in _mutate(f).breaking)


def test_a_new_optional_request_field_is_fine():
    r = _mutate(lambda s: _schemas(s)["AgentRunRequest"]["properties"].update(locale={"type": "string"}))
    assert r.breaking == []


def test_removing_an_accepted_request_value_breaks():
    r = _mutate(lambda s: _schemas(s)["DecisionRequest"]["properties"]["decision"]["enum"].remove("rejected"))
    assert any("no longer accepts values ['rejected']" in b for b in r.breaking)


def test_tightening_a_request_limit_breaks():
    def f(s):
        _schemas(s)["SampleRequest"]["properties"]["months"]["maximum"] = 3
    assert any("months: maximum tightened to 3" in b for b in _mutate(f).breaking)


def test_removing_an_endpoint_breaks():
    r = _mutate(lambda s: s["paths"].pop("/v1/tools"))
    assert r.breaking == ["GET /v1/tools: endpoint removed"]


def test_changing_the_success_status_breaks():
    def f(s):
        op = s["paths"]["/v1/datasets/sample"]["post"]
        op["responses"]["200"] = op["responses"].pop("201")
    assert any("success status changed" in b for b in _mutate(f).breaking)


def test_a_new_required_query_parameter_breaks():
    def f(s):
        s["paths"]["/v1/datasets/{dataset_id}/findings"]["get"]["parameters"].append(
            {"name": "since", "in": "query", "required": True, "schema": {"type": "string"}})
    assert any("'since' is now required" in b for b in _mutate(f).breaking)


# ---------- the release policy ----------

@pytest.mark.parametrize("old,new,expected", [
    ("0.1.0", "0.2.0", True), ("0.1.0", "0.1.1", False), ("0.9.0", "1.0.0", True),
    ("1.2.0", "1.3.0", False), ("1.2.0", "2.0.0", True),
])
def test_which_bumps_signal_a_breaking_release(old, new, expected):
    assert compat.signals_breaking(old, new) is expected


def test_breaking_changes_must_be_listed_under_breaking():
    log = "## [0.2.0] - 2027-01-10\n\n### Breaking\n\n- Removed x.\n\n## [0.1.0] - 2026-12-31\n\n### Added\n- y\n"
    assert compat.changelog_marks_breaking(log, "0.2.0")
    assert not compat.changelog_marks_breaking(log, "0.1.0")
    assert not compat.changelog_marks_breaking(log, "0.3.0")


# ---------- release helpers ----------

def _with_changelog(monkeypatch, tmp_path, text):
    p = tmp_path / "CHANGELOG.md"
    p.write_text(text, encoding="utf-8")
    monkeypatch.setattr(version, "CHANGELOG", p)
    return p


def test_stamp_dates_the_current_section(monkeypatch, tmp_path):
    v = version.source_version()
    p = _with_changelog(monkeypatch, tmp_path, f"# Changelog\n\n## [Unreleased]\n\n## [{v}] - unreleased\n\n### Added\n- x\n")
    version.stamp(today="2027-01-02")
    assert f"## [{v}] - 2027-01-02" in p.read_text(encoding="utf-8")


def test_release_check_prints_notes_only_when_everything_agrees(monkeypatch, tmp_path, capsys):
    v = version.source_version()
    _with_changelog(monkeypatch, tmp_path, f"## [{v}] - unreleased\n\n### Added\n- Thing.\n")
    assert version.release_check(f"v{v}") == 1
    assert "isn't dated" in capsys.readouterr().err

    _with_changelog(monkeypatch, tmp_path, f"## [{v}] - 2027-01-02\n\n### Added\n- Thing.\n\n## [0.0.1] - 2026-01-01\n- old\n")
    assert version.release_check("v9.9.9") == 1
    assert "doesn't match" in capsys.readouterr().err
    assert version.release_check(f"v{v}") == 0
    assert capsys.readouterr().out.strip() == "### Added\n- Thing."  # this release's notes, not older ones
