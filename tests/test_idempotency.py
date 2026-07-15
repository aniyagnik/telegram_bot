"""Tests idempotency: Telegram redelivers updates, so a retried
finalize_bill call with the same idempotency_key must be a no-op that
returns the cached result, never a second decrement/second bill."""


def test_retried_finalize_does_not_double_decrement(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    inventory = isolated_db["inventory"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "MAGGI-70G", 4)

    before = inventory.get_stock("MAGGI-70G")[0]["stock_qty"]

    r1 = finalize.finalize_bill(b["bill_id"], "upi", idempotency_key="telegram-update-42")
    assert r1["idempotent_replay"] is False

    # Telegram redelivers the exact same update — same idempotency_key.
    r2 = finalize.finalize_bill(b["bill_id"], "upi", idempotency_key="telegram-update-42")
    assert r2["idempotent_replay"] is True
    assert r2["total_rupees"] == r1["total_rupees"]

    # A third "retry" for good measure.
    r3 = finalize.finalize_bill(b["bill_id"], "upi", idempotency_key="telegram-update-42")
    assert r3["idempotent_replay"] is True

    after = inventory.get_stock("MAGGI-70G")[0]["stock_qty"]
    assert before - after == 4, "stock must be decremented exactly once across 3 finalize calls"


def test_different_idempotency_keys_are_independent_bills(isolated_db):
    """Sanity check the guard isn't overly broad: two genuinely different
    bills (different keys) must both go through."""
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    inventory = isolated_db["inventory"]

    before = inventory.get_stock("MAGGI-70G")[0]["stock_qty"]

    b1 = billing.start_bill()
    billing.add_item_to_bill(b1["bill_id"], "MAGGI-70G", 2)
    finalize.finalize_bill(b1["bill_id"], "cash", idempotency_key="update-A")

    b2 = billing.start_bill()
    billing.add_item_to_bill(b2["bill_id"], "MAGGI-70G", 3)
    finalize.finalize_bill(b2["bill_id"], "cash", idempotency_key="update-B")

    after = inventory.get_stock("MAGGI-70G")[0]["stock_qty"]
    assert before - after == 5, "two distinct bills must both decrement stock"
