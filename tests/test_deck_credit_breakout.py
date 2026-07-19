"""Regression tests for the Overview slide's credit (khata) breakout line.

Total revenue correctly includes credit sales (a sale is real revenue the
moment goods leave the shop, regardless of when — or whether — the
customer pays), but the headline number shouldn't be mistaken for cash
actually in hand. This adds a visible "of which: on credit" sub-line.
"""
from datetime import date

from pptx import Presentation


def _all_text(path: str) -> str:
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
    return "\n".join(chunks)


def test_overview_shows_credit_breakout_when_credit_sales_exist(isolated_db, tmp_path):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]

    b1 = billing.start_bill()
    billing.add_item_to_bill(b1["bill_id"], "AMUL-BUTTER-100G", 1)
    finalize.finalize_bill(b1["bill_id"], "cash", idempotency_key="k1")

    b2 = billing.start_bill()
    billing.add_item_to_bill(b2["bill_id"], "ATTA-LOOSE-KG", 1)
    credit_result = finalize.finalize_bill(
        b2["bill_id"], "credit", customer_name="Sharma", idempotency_key="k2",
    )

    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    text = _all_text(path)

    assert "of which: on credit (khata, uncollected)" in text
    assert f"Rs. {credit_result['total_rupees']:,.2f}" in text


def test_overview_omits_credit_breakout_when_no_credit_sales(isolated_db, tmp_path):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]

    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 1)
    finalize.finalize_bill(b["bill_id"], "cash", idempotency_key="k1")

    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    text = _all_text(path)

    assert "of which" not in text
