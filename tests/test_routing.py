"""Route by task: choices come from eval evidence, and routed mode never leaks what it promised to keep local."""

from pathlib import Path

import pytest

from ledgerhound.agent import ScriptedBackend
from ledgerhound.agent import __main__ as cli
from ledgerhound.agent.routing import (
    QUALITY_BARS,
    ROUTED_DEFAULTS,
    TASKS,
    Evidence,
    Route,
    choose,
    load_evidence,
    plan,
)
from ledgerhound.agent.trace import Tracer
from ledgerhound.analysis.llm_categorize import candidate_keys, is_candidate
from ledgerhound.generate.generator import write_dataset
from ledgerhound.ingest import read_transactions

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals" / "results"


def test_runtime_defaults_match_what_the_committed_evals_choose():
    ev = load_evidence(RESULTS)
    derived = {t: choose(t, ev[t]).model for t in TASKS}
    assert derived == ROUTED_DEFAULTS, "Eval results now pick different models. Update ROUTED_DEFAULTS and rerun evals/run_routing.py"


def test_committed_routing_report_is_current():
    import importlib.util
    spec = importlib.util.spec_from_file_location("run_routing", ROOT / "evals" / "run_routing.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (RESULTS / "routing.md").read_text(encoding="utf-8") == mod.report(RESULTS), "Run: uv run python evals/run_routing.py"


def test_prefers_a_local_model_that_meets_the_bar():
    c = choose("categorize", [Evidence("claude-x", 0.99, 0.001, 1000), Evidence("tiny", 0.86, 0, 9000)])
    assert c.model == "tiny" and c.meets_bar


def test_otherwise_takes_the_cheapest_cloud_model_that_meets_the_bar():
    c = choose("reason", [Evidence("tiny", 0.6, 0, 9000), Evidence("claude-big", 1.0, 0.04, 5000),
                          Evidence("claude-small", 0.96, 0.001, 4000), Evidence("claude-weak", 0.9, 0.0001, 4000)])
    assert c.model == "claude-small" and "best local scored 60.0%" in c.why


def test_when_nothing_meets_the_bar_it_says_so():
    c = choose("reason", [Evidence("tiny", 0.6, 0, 9000), Evidence("claude-weak", 0.9, 0.0001, 4000)])
    assert c.model == "claude-weak" and not c.meets_bar


def test_bars_are_explicit():
    assert QUALITY_BARS == {"categorize": 0.85, "reason": 0.95}


def test_plans_per_mode():
    kw = {"cloud_model": "claude-haiku-5-5", "local_model": "qwen3:4b-instruct"}
    assert plan("routed", llm_categorize=False, **kw) == {
        "categorize": Route("local", "qwen3:4b-instruct"), "reason": Route("cloud", "claude-haiku-5-5")}
    assert plan("cloud", llm_categorize=False, **kw)["categorize"] is None
    assert plan("cloud", llm_categorize=True, **kw)["categorize"] == Route("cloud", "claude-haiku-5-5")
    assert plan("local", llm_categorize=True, **kw) == {
        "categorize": Route("local", "qwen3:4b-instruct"), "reason": Route("local", "qwen3:4b-instruct")}


class _Unavailable:
    model, local = "qwen3:4b-instruct", True

    def complete(self, *a, **k):
        raise ConnectionError("Ollama is not running")


class _Categorizer:
    """A local stand-in that labels every fragment Shopping, and records what it was sent."""
    model, local = "qwen3:4b-instruct", True

    def __init__(self):
        self.sent = []

    def complete(self, system, messages, tools):
        import json
        keys = json.loads(messages[0]["content"])
        self.sent += keys
        return ScriptedBackend([[["assign_categories", {"assignments": [{"merchant": k, "category": "Shopping"} for k in keys]}]]]
                               ).complete(system, messages, tools)


def _holdout_csv(tmp_path):
    csv_path, _ = write_dataset(tmp_path, seed=1, fmt="alpha", holdout=True)
    return csv_path


def test_routed_mode_skips_categorization_rather_than_sending_it_to_the_cloud(tmp_path, capsys):
    txns = read_transactions(_holdout_csv(tmp_path))
    out, cat = cli.categorize_step(txns, Route("local", "qwen3:4b-instruct"), _Unavailable(), Tracer(None),
                                   soft_fail=True, unload_after=False)
    assert out is txns and cat is None
    assert "Nothing was sent to the cloud in its place" in capsys.readouterr().err


def test_outside_routed_mode_an_unavailable_model_is_an_error(tmp_path):
    txns = read_transactions(_holdout_csv(tmp_path))
    with pytest.raises(ConnectionError):
        cli.categorize_step(txns, Route("local", "qwen3:4b-instruct"), _Unavailable(), Tracer(None),
                            soft_fail=False, unload_after=False)


def test_routed_cli_sends_fragments_only_to_the_local_model(tmp_path, monkeypatch, capsys):
    csv_path = _holdout_csv(tmp_path)
    categorizer = _Categorizer()
    unknown_ids = [t.txn_id for t in read_transactions(csv_path) if is_candidate(t)][:25]
    reasoner = ScriptedBackend([[["get_transactions", {"txn_ids": unknown_ids}], ["get_spending_summary", {}]],
                                "Here is the overview. Analysis only, not financial advice."])
    built = []

    def fake_build(mode, model, allow_remote, cache=True, quiet=False):
        built.append((mode, model))
        return categorizer if mode == "local" else reasoner

    monkeypatch.setattr(cli, "_build_backend", fake_build)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-real-key")
    cli.main([str(csv_path), "Give me an overview", "--mode", "routed", "--no-trace"])

    assert built == [("cloud", "claude-haiku-5-5"), ("local", "qwen3:4b-instruct")]
    assert categorizer.sent == candidate_keys(read_transactions(csv_path))  # the fragments went to the local model...
    cloud_text = repr(reasoner.received)
    assert unknown_ids[0] in cloud_text and "UNKNOWN MERCHANT" in cloud_text  # real tool results about those rows flowed
    assert not any(k in cloud_text for k in categorizer.sent)              # ...and none of them reached the cloud one
    err = capsys.readouterr().err
    assert "Routed mode" in err and "kept on this machine" in err and "categorize: qwen3:4b-instruct (local)" in err
