"""Ledgerhound SDK quickstart. Start the API first: uv run python -m ledgerhound.api serve
Then, in a second terminal: uv run python examples/sdk_quickstart.py"""

from ledgerhound.client import Ledgerhound

with Ledgerhound(client_name="quickstart") as lh:
    ds = lh.create_sample_dataset(seed=42)  # synthetic data, in server memory only
    print(f"{ds.transaction_count} transactions, {ds.first_date} to {ds.last_date}")
    for f in lh.findings(ds.dataset_id, kind="price_increase"):
        d = f.details  # every number here was computed by code, not a model
        print(f"{f.merchant}: ${d['old_amount']} -> ${d['new_amount']} (+{d['increase_pct']}%)")
