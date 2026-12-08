import json
from datetime import date, timedelta
from decimal import Decimal

import pytest

from ledgerhound.analysis.detectors import (
    find_duplicates,
    find_price_increases,
    find_recurring,
    find_spikes,
    find_suspicious,
)
from ledgerhound.generate.generator import write_dataset
from ledgerhound.ingest import read_transactions
from ledgerhound.models import Transaction

SEEDS = [1, 2, 3, 42]


def _load(tmp_path, seed):
    csv_path, truth_path = write_dataset(tmp_path / str(seed), seed=seed, fmt="alpha")
    return read_transactions(csv_path), json.loads(truth_path.read_text())


def _rows(finding):
    return sorted(int(tid[1:]) for tid in finding.txn_ids)


def _labels(truth, kind):
    return [lb for lb in truth["labels"] if lb["type"] == kind]


def _t(row, day, amount, key="TEST MERCHANT", category="Shopping"):
    return Transaction(f"t{row:04d}", row, day, Decimal(amount), "desc", key, key, category)


# --- Against ground truth: exact match on merchant, kind, and evidence rows ---

@pytest.mark.parametrize("seed", SEEDS)
def test_recurring_matches_ground_truth(tmp_path, seed):
    txns, truth = _load(tmp_path, seed)
    expected = {lb["merchant"]: (lb["kind"], lb["rows"]) for lb in _labels(truth, "recurring")}
    found = {f.merchant: (f.details["kind"], _rows(f)) for f in find_recurring(txns)}
    assert found == expected


@pytest.mark.parametrize("seed", SEEDS)
def test_duplicates_match_ground_truth(tmp_path, seed):
    txns, truth = _load(tmp_path, seed)
    expected = {tuple(lb["rows"]) for lb in _labels(truth, "duplicate")}
    found = {tuple(_rows(f)) for f in find_duplicates(txns)}
    assert found == expected


@pytest.mark.parametrize("seed", SEEDS)
def test_suspicious_matches_ground_truth(tmp_path, seed):
    txns, truth = _load(tmp_path, seed)
    expected = {lb["rows"][0] for lb in _labels(truth, "injection")}
    assert {_rows(f)[0] for f in find_suspicious(txns)} == expected


# --- Hand-built edge cases ---

def test_irregular_purchases_are_not_recurring():
    start = date(2026, 1, 1)
    days = [0, 3, 12, 17, 29, 31, 44, 60]  # grocery-style irregular gaps
    txns = [_t(i + 1, start + timedelta(days=d), "-42.10") for i, d in enumerate(days)]
    assert find_recurring(txns) == []


def test_two_charges_are_not_enough():
    txns = [_t(1, date(2026, 1, 5), "-9.99"), _t(2, date(2026, 2, 5), "-9.99")]
    assert find_recurring(txns) == []


def test_monthly_charge_numbers_are_computed():
    txns = [_t(i + 1, date(2026, m, 10), "-10.00") for i, m in enumerate([1, 2, 3])]
    txns.append(_t(4, date(2026, 4, 10), "-12.99"))
    (f,) = find_recurring(txns)
    assert f.details["cadence"] == "monthly"
    assert f.details["latest_amount"] == "12.99"
    assert f.details["typical_amount"] == "10.00"
    assert f.details["annualized_cost"] == "155.88"  # 12.99 * 12
    assert f.details["next_expected_date"] == "2026-05-10"


def test_double_charge_does_not_break_cadence():
    days = [date(2026, 1, 5), date(2026, 2, 5), date(2026, 2, 5), date(2026, 3, 5)]
    txns = [_t(i + 1, d, "-15.49") for i, d in enumerate(days)]
    (rec,) = find_recurring(txns)
    assert rec.details["occurrences"] == 3
    (dup,) = find_duplicates(txns)
    assert dup.txn_ids == ("t0002", "t0003")


def test_three_identical_charges_make_one_pair():
    txns = [_t(i + 1, date(2026, 1, 5), "-4.50") for i in range(3)]
    assert len(find_duplicates(txns)) == 1


def test_income_is_never_a_duplicate_or_subscription():
    days = [date(2026, 1, 2), date(2026, 1, 2), date(2026, 2, 2), date(2026, 3, 2)]
    txns = [_t(i + 1, d, "3850.00", key="PAYROLL", category="Income") for i, d in enumerate(days)]
    assert find_duplicates(txns) == []
    assert find_recurring(txns) == []


# --- Step 3b: price increases and spikes ---

@pytest.mark.parametrize("seed", SEEDS)
def test_price_increases_match_ground_truth(tmp_path, seed):
    txns, truth = _load(tmp_path, seed)
    expected = {(lb["merchant"], tuple(lb["rows"]), lb["old_amount"], lb["new_amount"]) for lb in _labels(truth, "price_increase")}
    found = {(f.merchant, tuple(_rows(f)), f.details["old_amount"], f.details["new_amount"]) for f in find_price_increases(txns)}
    assert found == expected


@pytest.mark.parametrize("seed", SEEDS)
def test_spikes_match_ground_truth(tmp_path, seed):
    txns, truth = _load(tmp_path, seed)
    expected = {(lb["merchant"], lb["rows"][0]) for lb in _labels(truth, "spike")}
    found = {(f.merchant, _rows(f)[0]) for f in find_spikes(txns)}
    assert found == expected


def _monthly(amounts, key="TEST SUB", category="Subscriptions"):
    return [_t(i + 1, date(2026, i + 1, 10), f"-{a}", key=key, category=category) for i, a in enumerate(amounts)]


def test_variable_bill_is_not_a_price_increase():
    assert find_price_increases(_monthly(["95.10", "101.40", "88.20", "120.00", "97.35"], category="Utilities")) == []


def test_temporary_bump_is_not_a_price_increase():
    assert find_price_increases(_monthly(["10.00", "10.00", "12.00", "10.00", "10.00"])) == []


def test_latest_charge_increase_is_reported():
    (f,) = find_price_increases(_monthly(["10.00", "10.00", "10.00", "12.00"]))
    assert f.details["increase_pct"] == "20.0"
    assert f.details["annualized_increase"] == "24.00"
    assert f.txn_ids == ("t0003", "t0004")


def test_spike_needs_some_history():
    txns = [_t(i + 1, date(2026, 1, i + 1), "-50.00") for i in range(3)]
    txns.append(_t(4, date(2026, 1, 20), "-900.00"))
    assert find_spikes(txns) == []


def test_spike_numbers_are_computed():
    txns = [_t(i + 1, date(2026, 1, i + 1), "-50.00") for i in range(10)]
    txns.append(_t(11, date(2026, 1, 20), "-900.00"))
    (f,) = find_spikes(txns)
    assert f.details["baseline"] == "category"
    assert f.details["baseline_median"] == "50.00"
    assert f.details["times_median"] == "18.0"


def test_thin_category_falls_back_to_all_spending():
    txns = [_t(i + 1, date(2026, 1, i + 1), "-50.00", category="Groceries") for i in range(10)]
    txns.append(_t(11, date(2026, 1, 20), "-900.00", category="Shopping"))  # Shopping has no history
    (f,) = find_spikes(txns)
    assert f.details["baseline"] == "all_spending"
    assert f.details["category"] == "Shopping"
