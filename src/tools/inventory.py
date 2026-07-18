"""
Inventory skill. All prices in these public functions are accepted/returned
in RUPEES (not paise) since that's what the model and the owner speak in —
conversion to paise happens at this boundary only.

These functions are the ONLY place stock_qty is ever written outside of
billing.finalize_bill, and every write goes through StockLedgerEntry so
there's an audit trail independent of the running total.
"""
from sqlalchemy import update

from src.db.models import Product, StockLedgerEntry, UnitType
from src.db.session import get_session


class InventoryError(Exception):
    pass


def receive_stock(
    sku: str,
    qty: float,
    cost_price_rupees: float,
    name: str | None = None,
    unit_type: str | None = None,
    mrp_rupees: float | None = None,
    sell_price_rupees: float | None = None,
    hsn_code: str | None = None,
    gst_slab_percent: float | None = None,
    reorder_level: float | None = None,
) -> dict:
    """Record stock coming in. If `sku` doesn't exist yet, creates a new
    product — the model MUST supply name/unit_type/gst_slab_percent/hsn_code
    in that case (this is how "new item: Amul Butter 100g, GST 12%, MRP 62"
    is grounded instead of guessed)."""
    if qty <= 0:
        raise InventoryError("Quantity received must be positive.")

    with get_session() as session:
        product = session.query(Product).filter_by(sku=sku).one_or_none()
        if product is None:
            missing = [n for n, v in [
                ("name", name), ("unit_type", unit_type),
                ("gst_slab_percent", gst_slab_percent), ("hsn_code", hsn_code),
            ] if v is None]
            if missing:
                raise InventoryError(
                    f"'{sku}' is a new product — need {', '.join(missing)} to create it."
                )
            product = Product(
                sku=sku,
                name=name,
                unit_type=UnitType(unit_type),
                is_loose=(unit_type in (UnitType.KG.value, UnitType.LITRE.value, UnitType.ML.value, UnitType.G.value)),
                cost_price_paise=round(cost_price_rupees * 100),
                mrp_paise=round((mrp_rupees or cost_price_rupees * 1.15) * 100),
                sell_price_paise=round((sell_price_rupees or mrp_rupees or cost_price_rupees * 1.15) * 100),
                hsn_code=hsn_code,
                gst_slab_percent=gst_slab_percent,
                stock_qty=0.0,
                reorder_level=reorder_level or 0.0,
            )
            session.add(product)
            session.flush()
        else:
            product.cost_price_paise = round(cost_price_rupees * 100)
            if mrp_rupees is not None:
                product.mrp_paise = round(mrp_rupees * 100)
            if sell_price_rupees is not None:
                product.sell_price_paise = round(sell_price_rupees * 100)

        if product.id is not None:
            # Flush any pending price-field edits made above BEFORE the raw
            # atomic UPDATE below, and BEFORE the refresh() after it —
            # otherwise refresh() would reload from DB and silently discard
            # those in-memory changes since they were never persisted.
            session.flush()
            # Atomic increment, mirroring finalize_bill's atomic decrement.
            # A plain `product.stock_qty += qty` here would read a
            # possibly-stale value in Python and overwrite whatever a
            # concurrent finalize_bill decrement just committed (classic
            # lost-update) — this UPDATE...SET x = x + qty is computed by
            # the DB from the live row, so it can't lose a concurrent write.
            session.execute(
                update(Product).where(Product.sku == sku).values(stock_qty=Product.stock_qty + qty)
            )
            session.refresh(product)
        session.add(StockLedgerEntry(sku=sku, delta_qty=qty, reason="receive"))
        session.flush()

        return {
            "sku": product.sku, "name": product.name,
            "new_stock_qty": product.stock_qty,
            "cost_price_rupees": product.cost_price_paise / 100,
        }


def list_catalog() -> list[dict]:
    """Full product catalog — every SKU currently on file, with price and
    stock. This exists specifically for broad questions like 'what do you
    have' / 'what things are in store' / 'what food options do you sell'.
    get_stock(query) technically returns everything for query='' (an ilike
    '%%' matches all rows), but nothing signals that pattern to the model,
    so a vague catalog question was previously answered as a vague guess
    instead of an actual listing. This is the explicit, discoverable tool
    for that case."""
    return get_stock("")


def get_stock(query: str) -> list[dict]:
    """Case-insensitive substring match on sku/name/category — good enough
    for the model to resolve 'how much sugar is left' against
    SUGAR-LOOSE-KG, and also 'biscuit' against Parle-G via its category
    tag. The category match matters: a query like 'biscuit' has zero
    string overlap with 'Parle-G', so a name/sku-only match can never find
    it — that previously only "worked" when the model's own general
    knowledge happened to recall Parle-G is a biscuit brand, which is
    exactly why it worked in one test session and silently failed in
    another. Category data makes this deterministic.

    Returns price alongside stock so a plain 'what's the price of X'
    question can be answered directly from this one call — there is no
    legitimate reason to add_item_to_bill just to see what something
    costs. Returning ALL matches (not just the first) is also what lets
    the model notice genuine ambiguity itself: a query like 'atta' will
    come back with both AASHIRVAAD-ATTA-5KG and ATTA-LOOSE-KG, and a
    multi-match result is the signal to ask the owner which one they mean
    rather than silently picking one (see system_prompt.py)."""
    with get_session() as session:
        like = f"%{query.lower()}%"
        products = session.query(Product).filter(
            (Product.name.ilike(like)) | (Product.sku.ilike(like)) | (Product.category.ilike(like))
        ).all()
        results = [
            {"sku": p.sku, "name": p.name, "stock_qty": p.stock_qty,
             "unit_type": p.unit_type.value, "is_loose": p.is_loose,
             "reorder_level": p.reorder_level,
             "sell_price_rupees": p.sell_price_paise / 100,
             "mrp_rupees": p.mrp_paise / 100,
             "gst_slab_percent": p.gst_slab_percent,
             "hsn_code": p.hsn_code,
             "pack_size_value": p.pack_size_value,
             "pack_size_unit": p.pack_size_unit,
             "category": p.category}
            for p in products
        ]
        # Pre-formatted, same reasoning as billing.py's display_lines: a
        # real transcript showed the model's own free-text catalog listing
        # collide into "Parle-G- Rs.10.00" / "Toned Milk 500ml-Rs.27.00"
        # (missing separator before the price). Building the line once,
        # consistently, in code removes that failure mode entirely.
        for r in results:
            if r["pack_size_value"]:
                r["stock_display"] = f"{r['stock_qty']:g} packs of {r['pack_size_value']:g}{r['pack_size_unit']} in stock"
            else:
                r["stock_display"] = f"{r['stock_qty']:g} {r['unit_type']} in stock"
            # Price-only — a real test session flagged that a plain "what's
            # available" question doesn't need stock counts volunteered
            # unprompted (a customer/owner asking what's available wants
            # names and prices, not inventory levels). stock_display above
            # is still available as its own field for when stock/quantity
            # actually IS the question (see system_prompt.py).
            r["display_line"] = f"{r['name']} — Rs.{r['sell_price_rupees']:.2f}"
        return results


def get_low_stock() -> list[dict]:
    with get_session() as session:
        products = session.query(Product).filter(
            Product.stock_qty <= Product.reorder_level
        ).all()
        return [
            {"sku": p.sku, "name": p.name, "stock_qty": p.stock_qty,
             "reorder_level": p.reorder_level}
            for p in products
        ]
