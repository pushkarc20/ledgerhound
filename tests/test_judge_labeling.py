"""Judge calibration inputs: the corpus, the rubric, and the blind labeling tool."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

JUDGE = Path(__file__).resolve().parents[1] / "evals" / "judge"
sys.path.insert(0, str(JUDGE))
spec = importlib.util.spec_from_file_location("label", JUDGE / "label.py")
label = importlib.util.module_from_spec(spec)
spec.loader.exec_module(label)
import rubric  # noqa: E402

CORPUS = label.load_corpus()
TASKS = {t["id"] for t in json.loads((JUDGE.parents[0] / "agent_tasks.json").read_text(encoding="utf-8"))}


def test_corpus_covers_every_task_for_four_models():
    assert len(CORPUS) == 60 and len({r["id"] for r in CORPUS}) == 60
    models = {r["model"] for r in CORPUS}
    assert models == {"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "qwen3:4b-instruct"}
    for m in models:
        assert {r["task_id"] for r in CORPUS if r["model"] == m} == TASKS


def test_every_task_has_a_reference():
    ref = json.loads((JUDGE / "reference.json").read_text(encoding="utf-8"))
    assert TASKS <= set(ref)


def test_the_labeler_never_sees_the_model_or_the_automatic_verdict():
    shown = label.public(CORPUS[0])
    assert "model" not in shown and "auto_passed" not in shown
    assert not any(r["model"] in json.dumps(label.public(r)) for r in CORPUS)


def test_ratings_are_validated():
    ids = {CORPUS[0]["id"]}
    good = {"id": CORPUS[0]["id"], "answers_question": "yes", "accurate": "partly", "clear": "no", "overall": 3}
    row = label.validate(good, ids)
    assert row["overall"] == 3 and row["labeler"] == "human"
    for bad in ({**good, "overall": 6}, {**good, "clear": "maybe"}, {**good, "id": "nope"}, {k: v for k, v in good.items() if k != "accurate"}):
        with pytest.raises(ValueError):
            label.validate(bad, ids)


def test_the_latest_rating_of_an_answer_wins(tmp_path):
    p = tmp_path / "labels.jsonl"
    p.write_text(json.dumps({"id": "a", "overall": 2}) + "\n" + json.dumps({"id": "a", "overall": 4}) + "\n", encoding="utf-8")
    assert label.load_labels(p)["a"]["overall"] == 4


def test_rubric_text_names_every_criterion_and_score():
    text = rubric.as_text()
    assert all(k in text for k in rubric.CRITERIA) and all(f"- {s}:" in text for s in rubric.OVERALL)
