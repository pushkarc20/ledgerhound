"""Conformance scenario, Python SDK. Prints a JSON transcript; ts_client.mjs must print the identical one."""

import json
import sys

from ledgerhound.client import HumanConfirmationRequired, Ledgerhound, LedgerhoundError


def code_of(fn):
    try:
        fn()
    except LedgerhoundError as e:
        return e.code
    return None


with Ledgerhound(sys.argv[1], client_name="conformance") as lh:
    t = {"health": lh.health().status}
    ds = lh.create_sample_dataset(seed=42)
    t["dataset"] = [ds.transaction_count, ds.first_date, ds.last_date, ds.finding_counts]
    t["findings"] = sorted(f.finding_id for f in lh.findings(ds.dataset_id))
    t["price_increases"] = [[f.merchant, f.details["old_amount"], f.details["new_amount"]] for f in lh.findings(ds.dataset_id, "price_increase")]
    t["overview_count"] = lh.call_tool(ds.dataset_id, "get_dataset_overview")["transaction_count"]
    draft = lh.call_tool(ds.dataset_id, "draft_message", {"finding_id": "dup-001", "message_type": "dispute_charge"})
    t["draft"] = [draft["draft_id"], draft["status"]]
    t["drafts_listed"] = [[d.draft_id, d.status] for d in lh.list_drafts(ds.dataset_id)]
    try:
        lh.decide_draft(ds.dataset_id, draft["draft_id"], "approved_for_copy", confirmed_by_human=False)
        t["gate"] = None
    except HumanConfirmationRequired as e:
        t["gate"] = e.code
    t["decided"] = lh.decide_draft(ds.dataset_id, draft["draft_id"], "approved_for_copy", confirmed_by_human=True).status
    t["errors"] = {
        "decide_twice": code_of(lambda: lh.decide_draft(ds.dataset_id, draft["draft_id"], "rejected", confirmed_by_human=True)),
        "unknown_dataset": code_of(lambda: lh.get_dataset("ds_missing")),
        "unknown_tool": code_of(lambda: lh.call_tool(ds.dataset_id, "wire_money")),
        "bad_csv": code_of(lambda: lh.upload_csv("not,a,ledger\n1,2,3\n")),
    }
    lh.delete_dataset(ds.dataset_id)
    t["after_delete"] = code_of(lambda: lh.get_dataset(ds.dataset_id))
    print(json.dumps(t, indent=1, sort_keys=True))
