"""Regression tests for two analysis-deck bugs:

1. The deck had no slide showing individual purchases at all — only
   aggregated totals (Overview, top items, payment-mode split). Owners
   asked "which bills made up this number?" and the deck had no answer.
2. The payment-mode pie chart's data labels showed the raw revenue value
   run through a percent number format (e.g. "500000.0%") instead of an
   actual percentage share of the pie, because show_percentage was never
   set — see documents_deck._payment_mode_chart_slide.

Both are covered by reading the generated .pptx back with python-pptx,
same approach as test_deck_khata_slide.py.
"""
from datetime import date

from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE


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


def _finalize_a_bill(isolated_db, sku, qty, payment_mode):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    bill = billing.start_bill()
    billing.add_item_to_bill(bill["bill_id"], sku, qty)
    finalize.finalize_bill(bill["bill_id"], payment_mode)
    return bill["bill_id"]


def test_deck_includes_individual_purchases_slide_with_real_bills(isolated_db, tmp_path):
    _finalize_a_bill(isolated_db, "AASHIRVAAD-ATTA-5KG", 2, "cash")
    _finalize_a_bill(isolated_db, "AMUL-BUTTER-100G", 1, "upi")

    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    text = _all_text(path)

    assert "Individual Purchases" in text
    assert "Aashirvaad Atta 5kg x2" in text
    assert "Amul Butter 100g x1" in text
    assert "cash" in text and "upi" in text


def test_deck_individual_purchases_slide_handles_no_bills(isolated_db, tmp_path):
    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))
    text = _all_text(path)

    assert "Individual Purchases" in text
    assert "No finalized purchases in this date range." in text


def test_payment_mode_pie_chart_shows_percentage_not_raw_value(isolated_db, tmp_path):
    _finalize_a_bill(isolated_db, "AASHIRVAAD-ATTA-5KG", 2, "cash")
    _finalize_a_bill(isolated_db, "AMUL-BUTTER-100G", 1, "upi")

    from src.tools.documents_deck import generate_analysis_deck
    path = generate_analysis_deck(date.today(), date.today(), output_dir=str(tmp_path))

    prs = Presentation(path)
    chart = None
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_chart and shape.chart.chart_type == XL_CHART_TYPE.PIE:
                chart = shape.chart
    assert chart is not None

    plot = chart.plots[0]
    assert plot.data_labels.show_percentage is True
    assert plot.data_labels.show_value is False
