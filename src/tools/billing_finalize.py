"""
finalize_bill is where every "hard part" in the brief converges:

  - Oversell guard: for each line we issue
        UPDATE products SET stock_qty = stock_qty - :qty
        WHERE sku = :sku AND stock_qty >= :qty
    and check rowcount == 1. This single atomic statement IS the guard —
    there is no separate read-then-write, so nothing can race between
    checking stock and decrementing it.

  - Concurrency: the UPDATE above is safe under concurrent finalize calls
    for the SAME sku because the WHERE clause is evaluated by the DB engine
    atomically against the current row, whether that's SQLite's single
    writer + WAL/busy_timeout or Postgres row-level locking on UPDATE.
    Two bills selling the last 6 units of Maggi cannot both succeed: only
    one UPDATE's WHERE clause will match once the other has committed its
    decrement first (the loser gets rowcount == 0 -> BillingError, whole
    transaction rolls back, no partial decrement).

  - Idempotency: Telegram redelivers webhook updates. The caller passes the
    Telegram update_id as `idempotency_key`. We insert a Bill row with a
    UNIQUE constraint on idempotency_key. A retried finalize for the same
    key hits the unique constraint / finds the already-finalized bill and
    returns the CACHED result instead of re-running the decrement.

  - Credit sales: payment_mode="credit" is a real, first-class sale, not a
    bare balance note. It still decrements stock and computes GST like any
    other bill, and additionally charges the amount to customer_name's
    khata account (linked via ref_bill_id) once the sale itself has
    committed. Previously, "give item to customer on credit" had no
    supported path through finalize_bill at all, so the only option was to
    price a bill, abandon it unfinalized, and charge khata for the total
    by hand — which left stock un-decremented and the sale invisible to
    sales_summary/the analysis deck, and left an abandoned draft bill that
    could resurface via get_recoverable_draft() and get merged into a
    LATER, unrelated bill in the same chat.
"""
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from src.db.models import Bill, BillStatus, Product, StockLedgerEntry
from src.db.session import get_session
from src.tools import khata
from src.tools.billing import BillingError, _get_draft_bill, _preview


def finalize_bill(bill_id: int, payment_mode: str, payment_ref: str | None = None,
                   customer_name: str | None = None, idempotency_key: str | None = None) -> dict:
    if payment_mode not in ("cash", "upi", "card", "credit"):
        raise BillingError("payment_mode must be cash, upi, card, or credit.")
    if payment_mode == "credit" and not (customer_name and customer_name.strip()):
        raise BillingError(
            "customer_name is required to finalize a bill on credit (khata) — "
            "who is this being charged to?"
        )

    with get_session() as session:
        # --- idempotency: has this exact update already been processed? ---
        if idempotency_key:
            already = session.query(Bill).filter_by(idempotency_key=idempotency_key).one_or_none()
            if already is not None:
                return {**_preview(session, already), "idempotent_replay": True}

        bill = _get_draft_bill(session, bill_id)
        if not bill.items:
            raise BillingError("Cannot finalize an empty bill.")

        # --- sell-below-cost guardrail, checked before touching stock ---
        products_by_sku = {
            p.sku: p for p in session.query(Product).filter(
                Product.sku.in_([i.sku for i in bill.items])
            ).all()
        }
        for item in bill.items:
            product = products_by_sku[item.sku]
            if item.unit_price_paise < product.cost_price_paise:
                raise BillingError(
                    f"{product.name}: selling at ₹{item.unit_price_paise/100:.2f} is below "
                    f"cost ₹{product.cost_price_paise/100:.2f} — refusing without explicit override."
                )

        # --- oversell guard + atomic decrement, per line ---
        for item in bill.items:
            result = session.execute(
                update(Product)
                .where(Product.sku == item.sku, Product.stock_qty >= item.qty)
                .values(stock_qty=Product.stock_qty - item.qty)
            )
            if result.rowcount != 1:
                current = products_by_sku[item.sku].stock_qty
                raise BillingError(
                    f"Oversell blocked: {item.name_snapshot} — only {current} left, "
                    f"bill wants {item.qty}."
                )
            session.add(StockLedgerEntry(
                sku=item.sku, delta_qty=-item.qty, reason="sale", ref_bill_id=bill.id,
            ))

        preview = _preview(session, bill)
        bill.status = BillStatus.FINALIZED
        bill.payment_mode = payment_mode
        bill.payment_ref = payment_ref
        bill.subtotal_paise = round(preview["subtotal_rupees"] * 100)
        bill.cgst_paise = round(preview["cgst_rupees"] * 100)
        bill.sgst_paise = round(preview["sgst_rupees"] * 100)
        bill.total_paise = round(preview["total_rupees"] * 100)
        bill.idempotency_key = idempotency_key
        from datetime import datetime
        bill.finalized_at = datetime.utcnow()

        try:
            session.flush()
        except IntegrityError:
            # Lost the race on idempotency_key uniqueness — another
            # in-flight retry beat us to it. Roll back and return its result.
            session.rollback()
            with get_session() as s2:
                winner = s2.query(Bill).filter_by(idempotency_key=idempotency_key).one()
                return {**_preview(s2, winner), "idempotent_replay": True}

        # Captured as a plain value (not the ORM object) for use after this
        # `with` block exits below — bill will be detached once the session
        # closes, and expire_on_commit would force a re-query on any
        # attribute access at that point.
        finalized_bill_id = bill.id

    # Charging khata is done in its OWN session/transaction (charge_khata
    # opens one internally), so it must happen AFTER the `with` block above
    # has committed and released its write lock — calling it from inside
    # that still-open transaction would have this same thread/connection
    # waiting on a lock it is itself still holding (a self-deadlock under
    # SQLite, surfacing as a "database is locked" timeout). This point is
    # only reached on a genuine first-time finalize: both idempotent-replay
    # paths above already returned, so a retried/redelivered call can never
    # charge khata twice for the same bill.
    if payment_mode == "credit":
        khata.charge_khata(
            customer_name, preview["total_rupees"], ref_bill_id=finalized_bill_id,
            note=f"Credit sale — bill #{finalized_bill_id}",
        )

    return {**preview, "status": "finalized", "idempotent_replay": False}
