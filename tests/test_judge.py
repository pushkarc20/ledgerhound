"""The model judge and the agreement statistics, on made-up ratings (never the real human file)."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from ledgerhound.agent import ScriptedBackend

JUDGE_DIR = Path(__file__).resolve().parents[1] / "evals" / "judge"
sys.path.insert(0, str(JUDGE_DIR))


def _load(name):
    spec = importlib.util.spec_from_file_location(f"judge_{name}", JUDGE_DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


judge = _load("judge")
agreement = _load("agreement")
CORPUS = [json.loads(l) for l in (JUDGE_DIR / "corpus.jsonl").read_text(encoding="utf-8").splitlines()]
GOOD = {"reason": "Right numbers, clear.", "answers_question": "yes", "accurate": "yes", "clear": "partly", "overall": 4}


def test_the_judge_sees_what_the_human_saw_and_nothing_more():
    row = CORPUS[0]
    msg = judge.user_message(row)
    assert row["question"] in msg and row["reference"] in msg and row["answer"] in msg
    assert row["model"] not in msg and "auto_passed" not in msg and "passed" not in msg.lower().replace("passed the", "")


def test_the_judge_prompt_carries_the_shared_rubric():
    import rubric
    assert rubric.as_text() in judge.SYSTEM and "Length is not quality" in judge.SYSTEM


def test_a_valid_rating_is_recorded():
    rating, cost = judge.judge_one(ScriptedBackend([[["submit_rating", GOOD]]]), CORPUS[0], "scripted")
    assert rating["overall"] == 4 and rating["clear"] == "partly" and rating["labeler"] == f"scripted:{judge.PROMPT_VERSION}"
    assert cost == 0


def test_an_invalid_rating_gets_one_retry():
    backend = ScriptedBackend([[["submit_rating", {**GOOD, "overall": 9}]], [["submit_rating", GOOD]]])
    assert judge.judge_one(backend, CORPUS[0], "scripted")[0]["overall"] == 4


def test_two_invalid_ratings_are_recorded_as_errors_not_guessed():
    backend = ScriptedBackend(["I think it's good.", "Still prose."])
    rating, _ = judge.judge_one(backend, CORPUS[0], "scripted")
    assert "error" in rating and "overall" not in rating


@pytest.mark.parametrize("bad", [{**GOOD, "accurate": "mostly"}, {**GOOD, "overall": "five"}, {**GOOD, "overall": 0}, "4"])
def test_parse_rejects_anything_off_rubric(bad):
    with pytest.raises(ValueError):
        judge.parse(bad)


def test_the_split_is_fixed_and_roughly_even():
    dev = [r for r in CORPUS if agreement.split_of(r["id"]) == "dev"]
    assert 22 <= len(dev) <= 38
    models = {r["model"] for r in dev}
    assert len(models) == 4  # every answering model appears in the calibration half


def test_weighted_kappa():
    assert agreement.weighted_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5]) == pytest.approx(1.0)
    assert agreement.weighted_kappa([1, 2, 3, 4, 5], [5, 4, 3, 2, 1]) < 0
    # Near misses cost less than far misses.
    near = agreement.weighted_kappa([2, 3, 4, 5, 1], [3, 3, 4, 5, 1])
    far = agreement.weighted_kappa([2, 3, 4, 5, 1], [5, 3, 4, 5, 1])
    assert near > far


def test_spearman_handles_ties():
    assert agreement.spearman([1, 2, 2, 3], [10, 20, 20, 30]) == pytest.approx(1.0)
    assert agreement.spearman([1, 1, 1], [1, 2, 3]) is None  # no variation, no correlation


def test_compare_reports_bias_and_per_model_means():
    ids = [r["id"] for r in CORPUS]
    corpus = {r["id"]: r for r in CORPUS}
    human = {i: {"id": i, "overall": 3, "answers_question": "yes", "accurate": "yes", "clear": "yes"} for i in ids}
    judged = {i: {"id": i, "overall": 4, "answers_question": "yes", "accurate": "yes", "clear": "partly"} for i in ids}
    r = agreement.compare(corpus, human, judged, "all")
    assert r["n"] == 60 and r["bias"] == pytest.approx(1.0) and r["exact"] == 0 and r["within1"] == 1
    assert r["criteria"]["clear"]["agree"] == 0 and r["criteria"]["accurate"]["agree"] == 1
    assert set(r["by_model"]) == {"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "qwen3:4b-instruct"}


def test_the_judge_runner_writes_one_rating_per_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(judge, "OUT_DIR", tmp_path)
    backend = ScriptedBackend([[["submit_rating", GOOD]]] * 5)
    judge.main(["--model", "scripted", "--limit", "5"], backend=backend)
    rows = [json.loads(l) for l in (tmp_path / f"scripted-{judge.PROMPT_VERSION}.jsonl").read_text().splitlines()]
    assert len(rows) == 5 and all(r["overall"] == 4 for r in rows)
