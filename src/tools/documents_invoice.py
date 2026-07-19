"""
PDF invoice generation for a finalized bill.

Note: base-14 PDF fonts (Helvetica etc.) don't reliably include the ₹
glyph, so amounts are printed as "Rs. 123.45" to avoid tofu/black-box
rendering — see the pdf skill's guidance on avoiding unsupported glyphs.
"""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from src.db.models import Bill, BillStatus
from src.db.session import get_session
from src.tools.preferences import get_preferences


class DocumentError(Exception):
    pass


def _rs(paise: int) -> str:
    return f"Rs. {paise / 100:,.2f}"


def generate_invoice_pdf(bill_id: int, output_dir: str | None = None) -> str:
    output_dir = output_dir or os.environ.get("INVOICE_OUTPUT_DIR", "./generated/invoices")
    os.makedirs(output_dir, exist_ok=True)

    with get_session() as session:
        bill = session.query(Bill).filter_by(id=bill_id).one_or_none()
        if bill is None:
            raise DocumentError(f"No bill with id {bill_id}.")
        if bill.status != BillStatus.FINALIZED:
            raise DocumentError(f"Bill {bill_id} is {bill.status.value} — only finalized bills get invoices.")

        prefs = get_preferences()
        shop_name = prefs.get("shop_name", "Kirana Store")
        gstin = prefs.get("shop_gstin")
        address = prefs.get("shop_address")
        # A bare "—" on an actual tax invoice reads as something broke, not
        # as "please configure this" — a real test session flagged exactly
        # that confusion. GSTIN genuinely is optional for small unregistered
        # shops (below the GST registration threshold), so this doesn't
        # block invoice generation — it just says plainly what's missing
        # instead of leaving an unexplained blank/dash.
        gstin_line = f"GSTIN: {gstin}" if gstin else "GSTIN: not provided (set one via a shop preference)"

        path = os.path.join(output_dir, f"invoice_{bill_id}.pdf")
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle("ShopTitle", parent=styles["Title"], fontSize=16)

        doc = SimpleDocTemplate(path, pagesize=A5, topMargin=14 * mm, bottomMargin=14 * mm)
        IST = ZoneInfo("Asia/Kolkata")
        UTC = ZoneInfo("UTC")

        finalized_ist = bill.finalized_at.replace(tzinfo=UTC).astimezone(IST)

        story = [
            Paragraph(shop_name, title_style),
            *([Paragraph(address, styles["Normal"])] if address else []),
            Paragraph(gstin_line, styles["Normal"]),
            Spacer(1, 8),
            Paragraph(f"Tax Invoice — Bill #{bill.id}", styles["Heading2"]),
            Paragraph(f"Date: {finalized_ist.strftime('%d %b %Y, %I:%M %p')}", styles["Normal"]),
            Paragraph(f"Payment: {bill.payment_mode.upper()}"
                      + (f" (ref: {bill.payment_ref})" if bill.payment_ref else ""), styles["Normal"]),
            Spacer(1, 10),
        ]

        table_data = [["Item", "HSN", "Qty", "Rate", "CGST", "SGST", "Total"]]
        for item in bill.items:
            table_data.append([
                item.name_snapshot, item.hsn_code, f"{item.qty:g}", _rs(item.unit_price_paise),
                _rs(item.cgst_paise), _rs(item.sgst_paise), _rs(item.line_total_paise),
            ])

        table = Table(table_data, colWidths=[105, 30, 30, 55, 45, 45, 55])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2E4053")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ]))
        story.append(table)
        story.append(Spacer(1, 10))

        totals = [
            ["Subtotal", _rs(bill.subtotal_paise)],
            ["CGST", _rs(bill.cgst_paise)],
            ["SGST", _rs(bill.sgst_paise)],
            ["Total", _rs(bill.total_paise)],
        ]
        totals_table = Table(totals, colWidths=[100, 100], hAlign="RIGHT")
        totals_table.setStyle(TableStyle([
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ("LINEABOVE", (0, -1), (-1, -1), 0.75, colors.black),
        ]))
        story.append(totals_table)

        doc.build(story)
        return path
