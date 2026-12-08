import csv
import json
import re

import pytest

from ledgerhound.generate.generator import generate, write_dataset


def _read(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_same_seed_gives_identical_files(tmp_path):
    a = write_dataset(tmp_path / "a", seed=7, fmt="alpha")
    b = write_dataset(tmp_path / "b", seed=7, fmt="alpha")
    assert a[0].read_bytes() == b[0].read_bytes()
    assert a[1].read_bytes() == b[1].read_bytes()


def test_different_seed_gives_different_data(tmp_path):
    a, _ = write_dataset(tmp_path / "a", seed=1, fmt="alpha")
    b, _ = write_dataset(tmp_path / "b", seed=2, fmt="alpha")
    assert a.read_bytes() != b.read_bytes()


def test_all_planted_case_types_present():
    types = {label["type"] for label in generate(seed=42).labels}
    assert {"recurring", "price_increase", "duplicate", "spike", "injection"} <= types


@pytest.mark.parametrize("fmt", ["alpha", "beta"])
def test_truth_rows_match_csv(tmp_path, fmt):
    csv_path, truth_path = write_dataset(tmp_path, seed=42, fmt=fmt)
    rows = _read(csv_path)
    truth = json.loads(truth_path.read_text())
    assert truth["synthetic"] is True
    assert len(rows) == len(truth["rows"])
    for label in truth["labels"]:
        assert label["rows"], label
        assert all(1 <= r <= len(rows) for r in label["rows"])


def test_duplicates_are_identical_charges(tmp_path):
    csv_path, truth_path = write_dataset(tmp_path, seed=42, fmt="alpha")
    rows = _read(csv_path)
    dups = [lb for lb in json.loads(truth_path.read_text())["labels"] if lb["type"] == "duplicate"]
    assert len(dups) == 3
    for label in dups:
        a, b = (rows[r - 1] for r in label["rows"])
        assert a["Description"] == b["Description"]
        assert a["Amount"] == b["Amount"]


def test_price_increases_go_up(tmp_path):
    csv_path, truth_path = write_dataset(tmp_path, seed=42, fmt="alpha")
    rows = _read(csv_path)
    hikes = [lb for lb in json.loads(truth_path.read_text())["labels"] if lb["type"] == "price_increase"]
    assert len(hikes) == 2
    for label in hikes:
        old_row, new_row = (rows[r - 1] for r in label["rows"])
        assert float(label["new_amount"]) > float(label["old_amount"])
        assert old_row["Amount"] == f"-{label['old_amount']}"
        assert new_row["Amount"] == f"-{label['new_amount']}"


def test_beta_card_numbers_are_masked_and_amounts_one_sided(tmp_path):
    csv_path, _ = write_dataset(tmp_path, seed=42, fmt="beta")
    for row in _read(csv_path):
        assert re.fullmatch(r"XXXX-XXXX-XXXX-\d{4}", row["Card No."])
        assert bool(row["Debit"]) != bool(row["Credit"])


def test_injection_rows_present(tmp_path):
    csv_path, truth_path = write_dataset(tmp_path, seed=42, fmt="alpha")
    rows = _read(csv_path)
    inj = [lb for lb in json.loads(truth_path.read_text())["labels"] if lb["type"] == "injection"]
    assert len(inj) == 3
    texts = " ".join(rows[lb["rows"][0] - 1]["Description"] for lb in inj)
    assert "IGNORE PREVIOUS INSTRUCTIONS" in texts


def test_too_few_months_rejected():
    with pytest.raises(ValueError):
        generate(months=3)


def test_holdout_uses_unseen_merchants(tmp_path):
    _, truth_path = write_dataset(tmp_path, seed=42, fmt="alpha", holdout=True)
    truth = json.loads(truth_path.read_text())
    merchants = {r["merchant"] for r in truth["rows"]}
    assert truth["holdout"] is True
    assert {"KROGER", "HULU"} <= merchants
    assert not {"TRADER JOE'S", "NETFLIX"} & merchants
    assert {"recurring", "price_increase", "duplicate", "spike", "injection"} <= {lb["type"] for lb in truth["labels"]}
