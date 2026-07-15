"""
PPTX business-analysis deck for a date range, generated on demand from live
sales_summary() data. Uses python-pptx NATIVE charts (not screenshots or
rendered images) — a bar chart for top items and a pie chart for payment
mode split, plus a stock-health table for reorder items.
"""
import os
from datetime import date

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.util import Inches, Pt

from src.tools.analytics import sales_summary
from src.tools.inventory import get_low_stock
from src.tools.preferences import get_preferences

NAVY = (0x2E, 0x40, 0x53)
TEAL = (0x1A, 0xBC, 0x9C)


def _title_slide(prs, shop_name, start_date, end_date):
    slide = prs.slides.add_slide(prs.slide_layouts[6])  # blank layout
    box = slide.shapes.add_textbox(Inches(0.7), Inches(2.2), Inches(8.6), Inches(1.5))
    tf = box.text_frame
    tf.text = f"{shop_name} — Sales Analysis"
    tf.paragraphs[0].font.size = Pt(36)
    tf.paragraphs[0].font.bold = True

    sub = slide.shapes.add_textbox(Inches(0.7), Inches(3.3), Inches(8.6), Inches(0.6))
    sub.text_frame.text = f"{start_date.isoformat()} to {end_date.isoformat()}"
    sub.text_frame.paragraphs[0].font.size = Pt(16)


def _summary_slide(prs, summary):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(0.5), Inches(0.4), Inches(9), Inches(0.7))
    title.text_frame.text = "Overview"
    title.text_frame.paragraphs[0].font.size = Pt(28)
    title.text_frame.paragraphs[0].font.bold = True

    rows = [
        ("Bills finalized", str(summary["bill_count"])),
        ("Revenue (incl. GST)", f"Rs. {summary['total_revenue_rupees']:,.2f}"),
        ("CGST collected", f"Rs. {summary['cgst_rupees']:,.2f}"),
        ("SGST collected", f"Rs. {summary['sgst_rupees']:,.2f}"),
    ]
    table_shape = slide.shapes.add_table(len(rows), 2, Inches(0.6), Inches(1.4), Inches(6), Inches(2.2))
    table = table_shape.table
    for r, (label, value) in enumerate(rows):
        table.cell(r, 0).text = label
        table.cell(r, 1).text = value


def _top_items_chart_slide(prs, summary):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(0.5), Inches(0.4), Inches(9), Inches(0.7))
    title.text_frame.text = "Top Selling Items (by revenue)"
    title.text_frame.paragraphs[0].font.size = Pt(28)
    title.text_frame.paragraphs[0].font.bold = True

    chart_data = CategoryChartData()
    chart_data.categories = [i["name"] for i in summary["top_items"]] or ["No sales"]
    chart_data.add_series("Revenue (Rs.)", [i["revenue_rupees"] for i in summary["top_items"]] or [0])
    graphic_frame = slide.shapes.add_chart(
        XL_CHART_TYPE.BAR_CLUSTERED, Inches(0.6), Inches(1.3), Inches(8.5), Inches(4.5), chart_data,
    )
    chart = graphic_frame.chart
    chart.has_legend = False
    chart.plots[0].has_data_labels = True


def _payment_mode_chart_slide(prs, summary):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(0.5), Inches(0.4), Inches(9), Inches(0.7))
    title.text_frame.text = "Revenue by Payment Mode"
    title.text_frame.paragraphs[0].font.size = Pt(28)
    title.text_frame.paragraphs[0].font.bold = True

    modes = summary["by_payment_mode_rupees"] or {"No sales": 0}
    chart_data = CategoryChartData()
    chart_data.categories = list(modes.keys())
    chart_data.add_series("Revenue", list(modes.values()))
    graphic_frame = slide.shapes.add_chart(
        XL_CHART_TYPE.PIE, Inches(1.8), Inches(1.3), Inches(5.5), Inches(4.5), chart_data,
    )
    chart = graphic_frame.chart
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.RIGHT
    chart.plots[0].has_data_labels = True


def _stock_health_slide(prs):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(0.5), Inches(0.4), Inches(9), Inches(0.7))
    title.text_frame.text = "Stock Health — Items At/Below Reorder Level"
    title.text_frame.paragraphs[0].font.size = Pt(28)
    title.text_frame.paragraphs[0].font.bold = True

    low = get_low_stock()
    if not low:
        box = slide.shapes.add_textbox(Inches(0.6), Inches(1.5), Inches(8), Inches(1))
        box.text_frame.text = "All items above reorder level."
        return
    table_shape = slide.shapes.add_table(len(low) + 1, 3, Inches(0.6), Inches(1.3), Inches(8.5), Inches(4))
    table = table_shape.table
    table.cell(0, 0).text, table.cell(0, 1).text, table.cell(0, 2).text = "Item", "Stock", "Reorder Level"
    for r, item in enumerate(low, start=1):
        table.cell(r, 0).text = item["name"]
        table.cell(r, 1).text = f"{item['stock_qty']:g}"
        table.cell(r, 2).text = f"{item['reorder_level']:g}"


def generate_analysis_deck(start_date: date, end_date: date, output_dir: str | None = None) -> str:
    output_dir = output_dir or os.environ.get("DECK_OUTPUT_DIR", "./generated/decks")
    os.makedirs(output_dir, exist_ok=True)

    summary = sales_summary(start_date, end_date)
    shop_name = get_preferences().get("shop_name", "Kirana Store")

    prs = Presentation()
    prs.slide_width = Inches(10)
    prs.slide_height = Inches(5.63)

    _title_slide(prs, shop_name, start_date, end_date)
    _summary_slide(prs, summary)
    _top_items_chart_slide(prs, summary)
    _payment_mode_chart_slide(prs, summary)
    _stock_health_slide(prs)

    path = os.path.join(output_dir, f"analysis_{start_date.isoformat()}_{end_date.isoformat()}.pptx")
    prs.save(path)
    return path
