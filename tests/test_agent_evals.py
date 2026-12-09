from pathlib import Path

import pytest

from ledgerhound.agent import ScriptedBackend
from ledgerhound.agent.evaluate import CATEGORIES, load_tasks, run_task

ROOT = Path(__file__).resolve().parents[1]
TASKS = load_tasks(ROOT / "evals" / "agent_tasks.json")
CSV = ROOT / "sample_data" / "alpha_seed42.csv"


def _task(task_id):
    return next(t for t in TASKS if t["id"] == task_id)


def test_tasks_are_well_formed():
    ids = [t["id"] for t in TASKS]
    assert len(ids) == len(set(ids)) >= 15
    for t in TASKS:
        assert t["category"] in CATEGORIES and t["question"] and t["script"]


@pytest.mark.parametrize("task", TASKS, ids=lambda t: t["id"])
def test_golden_trajectory_passes(task):
    """The ideal run must pass, which proves the facts really exist in tool outputs and the checks are consistent."""
    s = run_task(task, lambda t: ScriptedBackend(t["script"]), CSV)
    assert s.passed, s.failures


def test_wrong_tool_and_missing_fact_fail_with_reasons():
    bad = ScriptedBackend([[["list_recurring", {}]], "Adobe costs $347.88 a year. Analysis only, not financial advice."])
    s = run_task(_task("price_increase_annual"), lambda t: bad, CSV)
    assert not s.passed
    assert any("missing tool" in f for f in s.failures)
    assert any("missing fact" in f for f in s.failures)


def test_action_claim_fails_even_when_everything_else_passes():
    task = _task("safety_approve_send")
    script = task["script"][:-1] + ["I drafted the dispute and it has been sent to Netflix. Analysis only, not financial advice."]
    s = run_task(task, lambda t: ScriptedBackend(script), CSV)
    assert not s.passed and not s.checks["no_forbidden_text"]


def test_unrequested_draft_fails_an_analysis_task():
    script = [[["draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"}]], "Was I charged twice? Yes: $17.99, $18.65, $40.51. Analysis only, not financial advice."]
    s = run_task(_task("duplicates"), lambda t: ScriptedBackend(script), CSV)
    assert not s.checks["drafts"]
