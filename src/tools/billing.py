"""
Billing skill.

Key invariant: a Bill only touches product.stock_qty when it is finalized
(see finalize_bill in billing_finalize.py). Everything in this file
operates on a DRAFT bill and its bill_items — building/editing a bill over
several chat turns is just CRUD on draft rows, no stock effects, so an
abandoned or edited draft never corrupts inventory.
"""
from datetime import datetime, timedelta

from src.db.models import Bill, BillItem, BillStatus, Product
from src.db.session import get_session
from src.tools.gst import compute_bill_tax, compute_line_tax

RECOVERABLE_DRAFT_MAX_AGE = timedelta(hours=6)


class BillingError(Exception):
    pass


def _validate_qty_for_unit(product: Product, qty: float) -> None:
    """Packaged/countable products (packet, dozen, piece) can only be sold
    in whole units — there's no such thing as half a packet of butter. A
    real test session surfaced this as a genuine data-integrity bug: stock
    for a packaged product had drifted to a fractional value (27.5 packets)
    because nothing ever rejected a fractional quantity for a non-loose
    product. Loose products (kg/g/litre/ml) are fine with fractions —
    that's the whole point of selling by weight/volume."""
    if not product.is_loose and qty != int(qty):
        raise BillingError(
            f"{product.name} is sold in whole {product.unit_type.value}s, not fractional amounts "
            f"— {qty} isn't valid. Did you mean {int(qty)} or {int(qty) + 1}?"
        )


def start_bill(chat_id: int | None = None) -> dict:
    """chat_id is never supplied by the model — the tool schema for
    start_bill takes no parameters (see registry.py), so a chat can only
    ever see/recover its OWN drafts. It's injected here by the agent loop
    from the session's own Telegram chat_id (see agent/loop.py), purely so
    get_recoverable_draft() below can scope recovery correctly."""
    with get_session() as session:
        bill = Bill(status=BillStatus.DRAFT, chat_id=chat_id)
        session.add(bill)
        session.flush()
        return {"bill_id": bill.id, "status": bill.status.value}


def get_recoverable_draft(chat_id: int) -> dict | None:
    """Used on ConversationSession startup (agent/loop.py) to recover from
    an in-memory session loss — e.g. a container restart mid-bill, where
    the model's own memory of the current bill_id is gone but the draft
    row itself is still sitting in the DB untouched (drafts never touch
    stock, so there's nothing unsafe about leaving one around).

    Scoped two ways so this can't leak or resurrect stale state:
      - chat_id: only ever looks at THIS chat's own drafts, never another
        owner's — a chat can't accidentally take over someone else's
        in-progress bill.
      - age: ignores anything older than RECOVERABLE_DRAFT_MAX_AGE. A
        draft from three days ago that the owner simply abandoned isn't
        "the bill they were just working on" — recovering it anyway would
        confuse the next session more than it'd help.
    """
    if chat_id is None:
        return None
    with get_session() as session:
        cutoff = datetime.utcnow() - RECOVERABLE_DRAFT_MAX_AGE
        bill = (
            session.query(Bill)
            .filter(Bill.chat_id == chat_id, Bill.status == BillStatus.DRAFT, Bill.created_at >= cutoff)
            .order_by(Bill.created_at.desc())
            .first()
        )
        if bill is None:
            return None
        return _preview(session, bill)


def _get_draft_bill(session, bill_id: int) -> Bill:
    bill = session.query(Bill).filter_by(id=bill_id).one_or_none()
    if bill is None:
        raise BillingError(f"No bill with id {bill_id}.")
    if bill.status != BillStatus.DRAFT:
        raise BillingError(f"Bill {bill_id} is {bill.status.value}, not editable.")
    return bill


def add_item_to_bill(bill_id: int, sku: str, qty: float) -> dict:
    """Adds or increments a line. Only a SOFT stock check here (draft bills
    don't reserve stock) so the owner gets an early warning, but the real
    guard is re-checked atomically at finalize time."""
    if qty <= 0:
        raise BillingError("Quantity must be positive.")

    with get_session() as session:
        bill = _get_draft_bill(session, bill_id)
        product = session.query(Product).filter_by(sku=sku).one_or_none()
        if product is None:
            raise BillingError(f"Unknown SKU '{sku}' — check get_stock first.")
        _validate_qty_for_unit(product, qty)

        existing = next((i for i in bill.items if i.sku == sku), None)
        new_qty = (existing.qty if existing else 0) + qty
        _validate_qty_for_unit(product, new_qty)

        if new_qty > product.stock_qty:
            raise BillingError(
                f"Only {product.stock_qty} {product.unit_type.value} of {product.name} "
                f"in stock — cannot add {new_qty}."
            )

        tax = compute_line_tax(product.sell_price_paise, new_qty, product.gst_slab_percent)
        if existing:
            existing.qty = new_qty
        else:
            existing = BillItem(sku=sku, name_snapshot=product.name, hsn_code=product.hsn_code, qty=new_qty,
                                 unit_price_paise=product.sell_price_paise,
                                 gst_slab_percent=product.gst_slab_percent,
                                 line_subtotal_paise=0, cgst_paise=0, sgst_paise=0, line_total_paise=0)
            # Append to the relationship (not session.add + manual bill_id) so
            # the already-loaded bill.items collection reflects the new row
            # immediately — otherwise _preview below would read a stale list.
            bill.items.append(existing)

        existing.line_subtotal_paise = tax.line_subtotal_paise
        existing.cgst_paise = tax.cgst_paise
        existing.sgst_paise = tax.sgst_paise
        existing.line_total_paise = tax.line_total_paise
        session.flush()
        return _preview(session, bill)


def remove_item_from_bill(bill_id: int, sku: str) -> dict:
    with get_session() as session:
        bill = _get_draft_bill(session, bill_id)
        existing = next((i for i in bill.items if i.sku == sku), None)
        if existing is None:
            raise BillingError(f"'{sku}' is not on bill {bill_id}.")
        bill.items.remove(existing)  # cascade="all, delete-orphan" deletes the row
        session.flush()
        return _preview(session, bill)


def edit_item_qty(bill_id: int, sku: str, new_qty: float) -> dict:
    if new_qty <= 0:
        return remove_item_from_bill(bill_id, sku)
    with get_session() as session:
        bill = _get_draft_bill(session, bill_id)
        product = session.query(Product).filter_by(sku=sku).one_or_none()
        existing = next((i for i in bill.items if i.sku == sku), None)
        if product is None or existing is None:
            raise BillingError(f"'{sku}' is not on bill {bill_id}.")
        _validate_qty_for_unit(product, new_qty)
        if new_qty > product.stock_qty:
            raise BillingError(f"Only {product.stock_qty} {product.unit_type.value} in stock.")
        tax = compute_line_tax(product.sell_price_paise, new_qty, product.gst_slab_percent)
        existing.qty = new_qty
        existing.line_subtotal_paise = tax.line_subtotal_paise
        existing.cgst_paise = tax.cgst_paise
        existing.sgst_paise = tax.sgst_paise
        existing.line_total_paise = tax.line_total_paise
        session.flush()
        return _preview(session, bill)


def preview_bill(bill_id: int) -> dict:
    with get_session() as session:
        bill = session.query(Bill).filter_by(id=bill_id).one_or_none()
        if bill is None:
            raise BillingError(f"No bill with id {bill_id}.")
        return _preview(session, bill)


def _preview(session, bill: Bill) -> dict:
    line_taxes = [compute_line_tax(i.unit_price_paise, i.qty, i.gst_slab_percent) for i in bill.items]
    totals = compute_bill_tax(line_taxes)
    items = [
        {"sku": i.sku, "name": i.name_snapshot, "qty": i.qty,
         "unit_price_rupees": i.unit_price_paise / 100,
         "line_total_rupees": i.line_total_paise / 100}
        for i in bill.items
    ]
    return {
        "bill_id": bill.id,
        "status": bill.status.value,
        "payment_mode": bill.payment_mode,
        "items": items,
        # Pre-formatted, ready to relay verbatim — see system_prompt.py.
        # Composing "{name} - {qty} x Rs.{price}" fresh in free text each
        # time is exactly what produced "Parle-G-1 x Rs.10.00" in a real
        # transcript: the product name itself ends in a hyphen, and the
        # model's own string-join collided with the qty suffix with no
        # separating space. Building it here once, consistently, removes
        # the model's role in getting spacing right at all.
        "display_lines": [
            f"{i['name']} — {i['qty']:g} x Rs.{i['unit_price_rupees']:.2f} = Rs.{i['line_total_rupees']:.2f}"
            for i in items
        ],
        "display_total": f"Total: Rs.{totals.total_paise / 100:.2f}",
        "subtotal_rupees": totals.subtotal_paise / 100,
        "cgst_rupees": totals.cgst_paise / 100,
        "sgst_rupees": totals.sgst_paise / 100,
        "total_rupees": totals.total_paise / 100,
    }
