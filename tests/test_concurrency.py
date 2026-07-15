"""Tests concurrency: two finalize_bill calls racing for stock that can't
satisfy both must not corrupt the stock total — exactly one succeeds."""
import threading


def test_concurrent_finalize_never_corrupts_stock(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    inventory = isolated_db["inventory"]

    # Amul Butter has 30 in stock (see seed catalog). Two bills each want
    # 20 — together they demand 40, more than exists, so exactly one must win.
    b1 = billing.start_bill()
    billing.add_item_to_bill(b1["bill_id"], "AMUL-BUTTER-100G", 20)
    b2 = billing.start_bill()
    billing.add_item_to_bill(b2["bill_id"], "AMUL-BUTTER-100G", 20)

    outcomes = {}

    def attempt(name, bill_id, key):
        try:
            finalize.finalize_bill(bill_id, "cash", idempotency_key=key)
            outcomes[name] = "OK"
        except finalize.BillingError:
            outcomes[name] = "BLOCKED"

    t1 = threading.Thread(target=attempt, args=("t1", b1["bill_id"], "race-A"))
    t2 = threading.Thread(target=attempt, args=("t2", b2["bill_id"], "race-B"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    outcomes_list = sorted(outcomes.values())
    assert outcomes_list == ["BLOCKED", "OK"], (
        f"exactly one of two conflicting bills must succeed, got {outcomes}"
    )

    stock = inventory.get_stock("AMUL-BUTTER-100G")[0]["stock_qty"]
    assert stock == 10.0, "stock must reflect exactly one 20-unit sale (30 - 20 = 10), never negative"


def test_concurrent_sale_and_stock_in_do_not_corrupt_total(isolated_db):
    """A sale and a stock-in happening 'at once' must both apply cleanly —
    neither should clobber the other's update."""
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    inventory = isolated_db["inventory"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "SUGAR-LOOSE-KG", 10)

    def do_sale():
        finalize.finalize_bill(b["bill_id"], "cash", idempotency_key="sale-1")

    def do_receive():
        inventory.receive_stock("SUGAR-LOOSE-KG", 50, cost_price_rupees=40)

    t1 = threading.Thread(target=do_sale)
    t2 = threading.Thread(target=do_receive)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    # seed stock is 100; -10 (sale) + 50 (receive) = 140, regardless of ordering
    stock = inventory.get_stock("SUGAR-LOOSE-KG")[0]["stock_qty"]
    assert stock == 140.0
