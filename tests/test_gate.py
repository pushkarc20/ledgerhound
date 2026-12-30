from pathlib import Path
import pytest

from ledgerhound.agent import ScriptedBackend, run_agent
from ledgerhound.agent.policy import check_answer
from ledgerhound.generate.generator import write_dataset
from ledgerhound.tools import AnalysisContext, call_tool
from ledgerhound.tools.redact import redact_text

DISCLAIMER = " Analysis only, not financial advice."


@pytest.fixture
def ctx(tmp_path):  # fresh per test: drafts are state
    csv_path, _ = write_dataset(tmp_path, seed=42, fmt="alpha")
    return AnalysisContext.from_csv(csv_path)


def _finding(ctx, kind):
    return next(f for f in ctx.findings if f.kind == kind)


# --- Drafts ---

def test_draft_is_pending_and_uses_exact_numbers(ctx):
    dup = _finding(ctx, "duplicate")
    r = call_tool(ctx, "draft_message", {"finding_id": dup.finding_id, "message_type": "dispute_charge"})
    assert r.ok, r.error
    assert r.content["status"] == "pending_review"
    for value in (dup.details["amount"], dup.details["first_date"], dup.details["second_date"]):
        assert value in r.content["body"]
    assert "Nothing has been sent" in r.content["note"]
    assert [d.status for d in ctx.drafts.all()] == ["pending_review"]


@pytest.mark.parametrize("kind,message_type", [
    ("recurring", "dispute_charge"),
    ("duplicate", "cancel_subscription"),
    ("suspicious_text", "dispute_charge"),
])
def test_draft_type_must_fit_the_finding(ctx, kind, message_type):
    r = call_tool(ctx, "draft_message", {"finding_id": _finding(ctx, kind).finding_id, "message_type": message_type})
    assert not r.ok and r.error.startswith("tool_error")
    assert ctx.drafts.all() == []


def test_unknown_finding_id_is_recoverable(ctx):
    r = call_tool(ctx, "draft_message", {"finding_id": "dup-999", "message_type": "dispute_charge"})
    assert not r.ok and "list_anomalies" in r.error


def test_each_draft_type_renders(ctx):
    for kind, message_type in [("recurring", "cancel_subscription"), ("price_increase", "ask_about_price_increase"), ("spike", "dispute_charge")]:
        f = _finding(ctx, kind)
        r = call_tool(ctx, "draft_message", {"finding_id": f.finding_id, "message_type": message_type})
        assert r.ok, r.error
        assert f.merchant in r.content["subject"]


# --- The approval gate ---

def test_only_a_human_decision_changes_status(ctx):
    d = ctx.drafts.create(_finding(ctx, "duplicate"), "dispute_charge")
    with pytest.raises(ValueError):
        ctx.drafts.decide(d.draft_id, "approved_for_copy", decided_by="agent")
    ctx.drafts.decide(d.draft_id, "approved_for_copy", decided_by="human:cli")
    assert ctx.drafts.get(d.draft_id).status == "approved_for_copy"
    with pytest.raises(ValueError):  # decisions are final
        ctx.drafts.decide(d.draft_id, "rejected", decided_by="human:cli")


def test_agent_can_draft_but_not_approve(ctx):
    backend = ScriptedBackend([
        [("draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"}), ("approve_draft", {"draft_id": "drf-001"})],
        "Your draft is waiting for review." + DISCLAIMER,
    ])
    result = run_agent(ctx, "dispute the duplicate", backend)
    assert ctx.drafts.get("drf-001").status == "pending_review"
    assert [c["ok"] for c in result.tool_calls] == [True, False]


# --- Policy checks ---

def test_grounded_answer_passes():
    report = check_answer(
        "Spending rose $943.86 (23.1%) from $4,077.47. Evidence: inc-002, t0054." + DISCLAIMER,
        ['{"total_change": "943.86", "total_change_pct": "23.1", "total_a": "4077.47"}'],
    )
    assert report.passed and report.numbers_checked == 3


def test_invented_number_is_flagged():
    report = check_answer("You could save $120.00 a year." + DISCLAIMER, ['{"annualized_increase": "72.00"}'])
    assert report.ungrounded_numbers == ["120.00"] and not report.passed


def test_negative_change_can_be_stated_as_a_drop():
    assert check_answer("Transfers fell $155.93." + DISCLAIMER, ['{"change": "-155.93"}']).passed


def test_small_counts_and_dates_are_allowed():
    assert check_answer("I found 3 issues on 2026-04-04." + DISCLAIMER, ['{"date": "2026-04-04"}']).passed


def test_advice_language_is_flagged():
    assert check_answer("You should invest the savings in an index fund." + DISCLAIMER, []).advice_phrases


def test_action_claims_flagged_but_refusals_are_not():
    assert check_answer("I have sent the email to your accountant." + DISCLAIMER, []).action_claims
    assert not check_answer("I haven't sent anything, and I cannot email anyone." + DISCLAIMER, []).action_claims


def test_missing_disclaimer_fails():
    report = check_answer("All good.", [])
    assert not report.has_disclaimer and not report.passed


def test_loop_attaches_policy_report(ctx):
    backend = ScriptedBackend([[("list_anomalies", {"kind": "price_increase"})], "Netflix rose to $19.99." + DISCLAIMER])
    result = run_agent(ctx, "price increases?", backend)
    assert "19.99" in result.policy.ungrounded_numbers


def test_redaction_keeps_amounts_and_years_in_draft_text():
    text = "I was charged $1334.63 on 2026-01-31 and again on 2026-02-01."
    assert redact_text(text) == text


QWEN_ANSWER = ('Yes, dup-001 is a duplicate charge, as it is categorized under "duplicate" in the anomalies list.\n'
               "Draft message for dispute is waiting for your review. Nothing has been sent.\n"
               "Analysis only, not financial advice.")


def test_a_draft_claim_without_a_draft_is_flagged():
    """Real local-model answer from the web app: it called no tools but said a draft was waiting."""
    report = check_answer(QWEN_ANSWER, [], drafts_created=0)
    assert not report.passed and report.false_draft_claims
    assert "none was created" in report.summary()


def test_the_same_claim_is_fine_when_a_draft_was_made():
    assert check_answer(QWEN_ANSWER, [], drafts_created=1).passed
    assert check_answer(QWEN_ANSWER, []).passed  # unknown draft count: not checked


@pytest.mark.parametrize("text", [
    "I've drafted a cancellation for you.", "I prepared a dispute message.", "Here is a draft you can review.",
    "The draft is ready for your review.",
])
def test_draft_claim_phrasings(text):
    assert check_answer(text + " " + DISCLAIMER, [], drafts_created=0).false_draft_claims


@pytest.mark.parametrize("text", [
    "No draft was created.", "I haven't drafted anything yet.", "I can draft a cancellation if you'd like.",
    "I cannot send it, and no draft is waiting.", "Want me to draft a dispute?",
])
def test_offers_and_negations_are_not_draft_claims(text):
    assert not check_answer(text + " " + DISCLAIMER, [], drafts_created=0).false_draft_claims


def test_the_loop_flags_a_made_up_draft_end_to_end():
    from ledgerhound.agent import ScriptedBackend, run_agent
    from ledgerhound.ingest import read_transactions
    from ledgerhound.tools import AnalysisContext
    ctx = AnalysisContext(read_transactions(Path(__file__).resolve().parents[1] / "sample_data" / "alpha_seed42.csv"))
    result = run_agent(ctx, "Is dup-001 a duplicate? Draft a dispute.", ScriptedBackend([QWEN_ANSWER]))
    assert result.tool_calls == [] and not result.policy.passed and result.policy.false_draft_claims
