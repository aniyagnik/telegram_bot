"""Tests the oversell guard: stock can never go negative, whether blocked
at draft-build time (soft check) or at finalize time (hard, atomic check)."""
import pytest


def test_draft_add_blocks_more_than_stock(isolated_db):
    billing = isolated_db["billing"]
    b = billing.start_bill()
    with pytest.raises(billing.BillingError, match="in stock"):
        billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 31)  # only 30 in stock


def test_finalize_blocks_oversell_even_if_stock_shrank_after_draft(isolated_db):
    """Simulates: owner builds a draft bill for the last few units, but
    stock is sold elsewhere before they hit 'finalize' — finalize must
    re-check live, not trust the draft-time snapshot."""
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    inventory = isolated_db["inventory"]

    b1 = billing.start_bill()
    billing.add_item_to_bill(b1["bill_id"], "AMUL-BUTTER-100G", 30)  # takes exactly all 30

    b2 = billing.start_bill()
    billing.add_item_to_bill(b2["bill_id"], "AMUL-BUTTER-100G", 30)  # also drafted against the same 30

    # First bill finalizes and legitimately takes all remaining stock.
    finalize.finalize_bill(b1["bill_id"], "cash", idempotency_key="k1")

    # Second bill's draft was built against stale stock — finalize must
    # refuse it now that stock is actually zero, not silently sell it.
    with pytest.raises(finalize.BillingError, match="Oversell blocked"):
        finalize.finalize_bill(b2["bill_id"], "cash", idempotency_key="k2")

    stock = inventory.get_stock("AMUL-BUTTER-100G")[0]
    assert stock["stock_qty"] == 0.0, "stock must never go negative"


def test_sell_below_cost_is_refused(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    from src.db.session import get_session
    from src.db.models import Product

    # Force a below-cost sell price directly on the product to simulate a
    # data-entry mistake, then confirm finalize still refuses to honor it.
    with get_session() as session:
        p = session.query(Product).filter_by(sku="MAGGI-70G").one()
        p.sell_price_paise = p.cost_price_paise - 100  # below cost

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "MAGGI-70G", 1)
    with pytest.raises(finalize.BillingError, match="below"):
        finalize.finalize_bill(b["bill_id"], "cash", idempotency_key="k3")
