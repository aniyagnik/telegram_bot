"""
PPTX business-analysis deck for a date range, generated on demand from live
sales_summary() data. Uses python-pptx NATIVE charts (not screenshots or
rendered images) — a bar chart for top items, a pie chart for payment mode
split, a khata/credit summary table, and a stock-health table for reorder
items.
"""
import os
from datetime import date

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

from src.tools.analytics import list_bills, sales_summary
from src.tools.inventory import get_low_stock
from src.tools.khata import list_khata_accounts
from src.tools.preferences import get_preferences

NAVY = RGBColor(0x2E, 0x40, 0x53)
TEAL = RGBColor(0x1A, 0xBC, 0x9C)
LIGHT_GREY = RGBColor(0xF2, 0xF3, 0xF5)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
DARK_TEXT = RGBColor(0x22, 0x22, 0x22)
AMBER = RGBColor(0xE0, 0x8E, 0x0B)

_PIE_PALETTE = [TEAL, NAVY, AMBER, RGBColor(0x8E, 0x44, 0xAD), RGBColor(0x27, 0xAE, 0x60)]


def _blank_slide(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def _title_box(slide, text, top=Inches(0.4), color=DARK_TEXT):
    box = slide.shapes.add_textbox(Inches(0.5), top, Inches(9), Inches(0.7))
    tf = box.text_frame
    tf.text = text
    tf.paragraphs[0].font.size = Pt(28)
    tf.paragraphs[0].font.bold = True
    tf.paragraphs[0].font.color.rgb = color
    return box


def _style_table_header(table, n_cols):
    for c in range(n_cols):
        cell = table.cell(0, c)
        cell.fill.solid()
        cell.fill.fore_color.rgb = NAVY
        for p in cell.text_frame.paragraphs:
            p.font.bold = True
            p.font.color.rgb = WHITE
            p.font.size = Pt(14)


def _style_table_body(table, n_rows, n_cols, start_row=1):
    for r in range(start_row, n_rows):
        for c in range(n_cols):
            cell = table.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = LIGHT_GREY if r % 2 == 0 else WHITE
            for p in cell.text_frame.paragraphs:
                p.font.size = Pt(13)
                p.font.color.rgb = DARK_TEXT


def _title_slide(prs, shop_name, start_date, end_date):
    slide = _blank_slide(prs)
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY

    box = slide.shapes.add_textbox(Inches(0.7), Inches(2.1), Inches(8.6), Inches(1.5))
    tf = box.text_frame
    tf.text = f"{shop_name}"
    tf.paragraphs[0].font.size = Pt(40)
    tf.paragraphs[0].font.bold = True
    tf.paragraphs[0].font.color.rgb = WHITE
    p2 = tf.add_paragraph()
    p2.text = "Sales Analysis"
    p2.font.size = Pt(24)
    p2.font.color.rgb = TEAL

    sub = slide.shapes.add_textbox(Inches(0.7), Inches(3.5), Inches(8.6), Inches(0.6))
    sub.text_frame.text = f"{start_date.strftime('%d %b %Y')} — {end_date.strftime('%d %b %Y')}"
    sub.text_frame.paragraphs[0].font.size = Pt(16)
    sub.text_frame.paragraphs[0].font.color.rgb = WHITE


def _summary_slide(prs, summary):
    slide = _blank_slide(prs)
    _title_box(slide, "Overview")

    credit_rupees = summary["by_payment_mode_rupees"].get("credit", 0)

    rows = [
        ("Bills finalized", str(summary["bill_count"])),
        ("Revenue (incl. GST)", f"Rs. {summary['total_revenue_rupees']:,.2f}"),
    ]
    if credit_rupees:
        # Revenue above includes credit (khata) sales — a sale is real
        # revenue and real GST liability the moment goods leave the shop,
        # whether or not the customer has paid yet. This line exists so
        # that figure isn't mistaken for cash actually collected: it
        # breaks out how much of it is still sitting as an uncollected
        # khata balance rather than cash/UPI/card in hand.
        rows.append(("  of which: on credit (khata, uncollected)", f"Rs. {credit_rupees:,.2f}"))
    rows += [
        ("CGST collected", f"Rs. {summary['cgst_rupees']:,.2f}"),
        ("SGST collected", f"Rs. {summary['sgst_rupees']:,.2f}"),
    ]
    table_shape = slide.shapes.add_table(len(rows) + 1, 2, Inches(0.6), Inches(1.4), Inches(6.5), Inches(3.2))
    table = table_shape.table
    table.columns[0].width = Inches(4)
    table.columns[1].width = Inches(2.5)
    table.cell(0, 0).text, table.cell(0, 1).text = "Metric", "Value"
    _style_table_header(table, 2)
    for r, (label, value) in enumerate(rows, start=1):
        table.cell(r, 0).text = label
        table.cell(r, 1).text = value
        table.cell(r, 1).text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
    _style_table_body(table, len(rows) + 1, 2)
    # Emphasize the headline revenue figure (always row 2 — "of which"
    # is appended after it, never inserted before).
    for p in table.cell(2, 1).text_frame.paragraphs:
        p.font.bold = True
        p.font.size = Pt(16)
        p.font.color.rgb = NAVY
    if credit_rupees:
        # De-emphasize the "of which" sub-line: smaller, italic, muted —
        # visually subordinate to the headline revenue figure above it.
        for c in (0, 1):
            for p in table.cell(3, c).text_frame.paragraphs:
                p.font.italic = True
                p.font.size = Pt(12)
                p.font.color.rgb = RGBColor(0x77, 0x77, 0x77)


def _top_items_chart_slide(prs, summary):
    slide = _blank_slide(prs)
    _title_box(slide, "Top Selling Items (by revenue)")

    chart_data = CategoryChartData()
    chart_data.categories = [i["name"] for i in summary["top_items"]] or ["No sales"]
    chart_data.add_series("Revenue (Rs.)", [i["revenue_rupees"] for i in summary["top_items"]] or [0])
    graphic_frame = slide.shapes.add_chart(
        XL_CHART_TYPE.BAR_CLUSTERED, Inches(0.6), Inches(1.3), Inches(8.5), Inches(4.0), chart_data,
    )
    chart = graphic_frame.chart
    chart.has_legend = False
    chart.has_title = False
    plot = chart.plots[0]
    plot.has_data_labels = True
    plot.data_labels.number_format = '"Rs."#,##0'
    plot.data_labels.number_format_is_linked = False
    series = plot.series[0]
    series.format.fill.solid()
    series.format.fill.fore_color.rgb = TEAL
    chart.category_axis.tick_labels.font.size = Pt(12)
    chart.value_axis.has_major_gridlines = False


def _payment_mode_chart_slide(prs, summary):
    slide = _blank_slide(prs)
    _title_box(slide, "Revenue by Payment Mode")

    modes = summary["by_payment_mode_rupees"] or {"No sales": 0}
    chart_data = CategoryChartData()
    chart_data.categories = list(modes.keys())
    chart_data.add_series("Revenue", list(modes.values()))
    graphic_frame = slide.shapes.add_chart(
        XL_CHART_TYPE.PIE, Inches(1.8), Inches(1.3), Inches(5.5), Inches(4.2), chart_data,
    )
    chart = graphic_frame.chart
    chart.has_legend = True
    chart.legend.position = XL_LEGEND_POSITION.RIGHT
    chart.legend.include_in_layout = False
    plot = chart.plots[0]
    plot.has_data_labels = True
    # Bug fix: number_format alone only controls how a label's *value* is
    # formatted — it doesn't make the label show a percentage share. Without
    # show_percentage (and show_value=False), each slice was labelled with
    # its raw revenue run through a percent format, e.g. Rs. 5,000 rendered
    # as "500000.0%" instead of an actual share of the pie. show_percentage
    # tells PowerPoint to compute value / total itself; number_format then
    # controls how that computed share is displayed.
    plot.data_labels.show_percentage = True
    plot.data_labels.show_value = False
    plot.data_labels.number_format = '0.0%'
    plot.data_labels.number_format_is_linked = False
    for i, point in enumerate(plot.series[0].points):
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = _PIE_PALETTE[i % len(_PIE_PALETTE)]


_MAX_PURCHASE_ROWS = 15


def _format_items(items):
    return ", ".join(f"{i['name']} x{i['qty']:g}" for i in items)


def _individual_purchases_slide(prs, bills):
    """Line-level list of each finalized bill in the range — previously the
    deck only ever showed aggregated totals (Overview, top items, payment
    split), with no slide letting the owner see the actual individual
    purchases behind those numbers."""
    slide = _blank_slide(prs)
    _title_box(slide, "Individual Purchases")

    if not bills:
        box = slide.shapes.add_textbox(Inches(0.6), Inches(1.5), Inches(8), Inches(1))
        box.text_frame.text = "No finalized purchases in this date range."
        return

    shown = bills[:_MAX_PURCHASE_ROWS]
    rows = len(shown) + 1
    table_shape = slide.shapes.add_table(
        rows, 4, Inches(0.4), Inches(1.2), Inches(9.2), Inches(min(3.9, 0.35 * rows)),
    )
    table = table_shape.table
    table.columns[0].width = Inches(1.5)
    table.columns[1].width = Inches(5.0)
    table.columns[2].width = Inches(1.3)
    table.columns[3].width = Inches(1.4)
    table.cell(0, 0).text = "Time"
    table.cell(0, 1).text = "Items"
    table.cell(0, 2).text = "Payment"
    table.cell(0, 3).text = "Total"
    _style_table_header(table, 4)
    for r, bill in enumerate(shown, start=1):
        table.cell(r, 0).text = bill["finalized_at_ist"].strftime("%d %b %H:%M")
        table.cell(r, 1).text = _format_items(bill["items"])
        table.cell(r, 2).text = bill["payment_mode"]
        table.cell(r, 3).text = f"Rs. {bill['total_rupees']:,.2f}"
        table.cell(r, 3).text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
    _style_table_body(table, rows, 4)
    for r in range(1, rows):
        for c in range(4):
            table.cell(r, c).text_frame.paragraphs[0].font.size = Pt(11)

    if len(bills) > _MAX_PURCHASE_ROWS:
        note = slide.shapes.add_textbox(Inches(0.4), Inches(5.15), Inches(9), Inches(0.4))
        note.text_frame.text = (
            f"Showing most recent {_MAX_PURCHASE_ROWS} of {len(bills)} purchases."
        )
        note.text_frame.paragraphs[0].font.size = Pt(11)
        note.text_frame.paragraphs[0].font.color.rgb = DARK_TEXT


def _khata_slide(prs):
    """Outstanding customer credit (khata) — a real business metric a
    kirana owner cares about, previously missing from this deck entirely."""
    slide = _blank_slide(prs)
    _title_box(slide, "Customer Credit (Khata)")

    accounts = list_khata_accounts()
    total_outstanding = sum(a["balance_rupees"] for a in accounts)

    total_box = slide.shapes.add_textbox(Inches(0.6), Inches(1.1), Inches(8.5), Inches(0.6))
    tf = total_box.text_frame
    tf.text = f"Total outstanding: Rs. {total_outstanding:,.2f}"
    tf.paragraphs[0].font.size = Pt(18)
    tf.paragraphs[0].font.bold = True
    tf.paragraphs[0].font.color.rgb = NAVY

    if not accounts:
        box = slide.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(8), Inches(1))
        box.text_frame.text = "No customers currently have an outstanding khata balance."
        return

    table_shape = slide.shapes.add_table(
        len(accounts) + 1, 2, Inches(0.6), Inches(1.9), Inches(6), Inches(min(3.4, 0.4 * (len(accounts) + 1))),
    )
    table = table_shape.table
    table.columns[0].width = Inches(4)
    table.columns[1].width = Inches(2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Customer", "Balance"
    _style_table_header(table, 2)
    for r, account in enumerate(accounts, start=1):
        table.cell(r, 0).text = account["customer_name"]
        table.cell(r, 1).text = f"Rs. {account['balance_rupees']:,.2f}"
        table.cell(r, 1).text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
    _style_table_body(table, len(accounts) + 1, 2)


def _stock_health_slide(prs):
    slide = _blank_slide(prs)
    _title_box(slide, "Stock Health — Items At/Below Reorder Level")

    low = get_low_stock()
    if not low:
        box = slide.shapes.add_textbox(Inches(0.6), Inches(1.5), Inches(8), Inches(1))
        box.text_frame.text = "All items above reorder level."
        return
    table_shape = slide.shapes.add_table(
        len(low) + 1, 3, Inches(0.6), Inches(1.3), Inches(8.5), Inches(min(4.0, 0.4 * (len(low) + 1))),
    )
    table = table_shape.table
    table.cell(0, 0).text, table.cell(0, 1).text, table.cell(0, 2).text = "Item", "Stock", "Reorder Level"
    _style_table_header(table, 3)
    for r, item in enumerate(low, start=1):
        table.cell(r, 0).text = item["name"]
        table.cell(r, 1).text = f"{item['stock_qty']:g}"
        table.cell(r, 2).text = f"{item['reorder_level']:g}"
    _style_table_body(table, len(low) + 1, 3)


def generate_analysis_deck(start_date: date, end_date: date, output_dir: str | None = None) -> str:
    output_dir = output_dir or os.environ.get("DECK_OUTPUT_DIR", "./generated/decks")
    os.makedirs(output_dir, exist_ok=True)

    summary = sales_summary(start_date, end_date)
    bills = list_bills(start_date, end_date)
    shop_name = get_preferences().get("shop_name", "Kirana Store")

    prs = Presentation()
    prs.slide_width = Inches(10)
    prs.slide_height = Inches(5.63)

    _title_slide(prs, shop_name, start_date, end_date)
    _summary_slide(prs, summary)
    _top_items_chart_slide(prs, summary)
    _payment_mode_chart_slide(prs, summary)
    _individual_purchases_slide(prs, bills)
    _khata_slide(prs)
    _stock_health_slide(prs)

    path = os.path.join(output_dir, f"analysis_{start_date.isoformat()}_{end_date.isoformat()}.pptx")
    prs.save(path)
    return path
