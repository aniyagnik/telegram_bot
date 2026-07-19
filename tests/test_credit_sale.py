"""Regression tests for payment_mode="credit" on finalize_bill.

Before this, "give item to customer on credit" had no supported path
through finalize_bill at all — the only option was to price a bill and
abandon it unfinalized while charging khata by hand. That silently left
stock un-decremented and made the sale invisible to sales_summary/the
analysis deck. These tests confirm the credit path now behaves like a
real sale end to end.
"""
import pytest


def test_credit_sale_requires_customer_name(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 1)

    with pytest.raises(finalize.BillingError, match="customer_name is required"):
        finalize.finalize_bill(b["bill_id"], "credit", idempotency_key="k1")


def test_rejects_unknown_payment_mode(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 1)

    with pytest.raises(finalize.BillingError, match="cash, upi, card, or credit"):
        finalize.finalize_bill(b["bill_id"], "cheque", idempotency_key="k1")


def test_credit_sale_decrements_stock_charges_khata_and_links_bill(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    inventory = isolated_db["inventory"]
    khata = isolated_db["khata"]

    before = inventory.get_stock("ATTA-LOOSE-KG")[0]["stock_qty"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "ATTA-LOOSE-KG", 1)  # Rs.38.00/kg
    result = finalize.finalize_bill(
        b["bill_id"], "credit", customer_name="Sharma", idempotency_key="k-credit-1",
    )

    assert result["status"] == "finalized"

    after = inventory.get_stock("ATTA-LOOSE-KG")[0]["stock_qty"]
    assert after == before - 1, "credit sale must decrement stock exactly like any other sale"

    balance = khata.get_khata_balance("Sharma")
    assert balance["balance_rupees"] == pytest.approx(result["total_rupees"])


def test_credit_sale_idempotent_replay_does_not_double_charge_khata(isolated_db):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    khata = isolated_db["khata"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 1)

    first = finalize.finalize_bill(
        b["bill_id"], "credit", customer_name="Kumar", idempotency_key="dup-key",
    )
    replay = finalize.finalize_bill(
        b["bill_id"], "credit", customer_name="Kumar", idempotency_key="dup-key",
    )

    assert replay["idempotent_replay"] is True
    balance = khata.get_khata_balance("Kumar")
    assert balance["balance_rupees"] == pytest.approx(first["total_rupees"]), \
        "a redelivered finalize call must not charge khata a second time"


def test_credit_sale_appears_in_sales_summary_and_deck(isolated_db, tmp_path):
    from datetime import date

    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "ATTA-LOOSE-KG", 1)
    result = finalize.finalize_bill(
        b["bill_id"], "credit", customer_name="Sharma", idempotency_key="k-deck",
    )

    import src.tools.analytics as analytics_module
    summary = analytics_module.sales_summary(date.today(), date.today())
    assert summary["bill_count"] == 1
    assert summary["by_payment_mode_rupees"].get("credit") == pytest.approx(result["total_rupees"])

    from src.tools.documents_deck import generate_analysis_deck
    from pptx import Presentation

    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    prs = Presentation(path)
    chunks = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                chunks.append(shape.text_frame.text)
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        chunks.append(cell.text)
    text = "\n".join(chunks)

    assert "Loose Atta" in text and "credit" in text, \
        "a finalized credit sale must show up on the Individual Purchases slide"
    assert "Sharma" in text, "and the same sale's khata balance should still show on the khata slide"
