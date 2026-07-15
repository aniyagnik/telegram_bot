"""
GST calculation engine — pure functions, no DB/IO. Isolated so it can be
unit-tested in isolation and reused by billing.py and documents.py.

Rounding rule: GST is computed PER LINE ITEM first, each rounded to the
nearest paisa, and the bill total is the sum of already-rounded lines.
This matches how real Indian GST invoices round (line-wise), and avoids
the class of bug where rounding only the grand total silently drifts from
what each line item's tax breakup shows.

Intra-state sales split total GST into CGST + SGST equally (each is half
the item's slab rate). This assignment assumes the shop and customer are
always in the same state (a card kirana counter), so we only implement
the intra-state CGST+SGST split, not inter-state IGST.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class LineTax:
    line_subtotal_paise: int
    cgst_paise: int
    sgst_paise: int
    line_total_paise: int


def compute_line_tax(unit_price_paise: int, qty: float, gst_slab_percent: float) -> LineTax:
    """Compute tax for a single bill line.

    unit_price_paise is treated as GST-exclusive (the shop's sell price
    before tax) — a standard kirana convention where MRP is inclusive but
    the counter sells off a pre-tax price list.
    """
    if unit_price_paise < 0:
        raise ValueError("unit_price_paise cannot be negative")
    if qty <= 0:
        raise ValueError("qty must be positive")
    if gst_slab_percent < 0:
        raise ValueError("gst_slab_percent cannot be negative")

    subtotal = unit_price_paise * qty
    total_gst = subtotal * (gst_slab_percent / 100.0)
    cgst = total_gst / 2.0
    sgst = total_gst / 2.0

    subtotal_r = round(subtotal)
    cgst_r = round(cgst)
    sgst_r = round(sgst)
    total_r = subtotal_r + cgst_r + sgst_r

    return LineTax(
        line_subtotal_paise=subtotal_r,
        cgst_paise=cgst_r,
        sgst_paise=sgst_r,
        line_total_paise=total_r,
    )


@dataclass(frozen=True)
class BillTax:
    subtotal_paise: int
    cgst_paise: int
    sgst_paise: int
    total_paise: int


def compute_bill_tax(lines: list[LineTax]) -> BillTax:
    """Sum already-rounded line taxes into a bill-level breakup."""
    return BillTax(
        subtotal_paise=sum(l.line_subtotal_paise for l in lines),
        cgst_paise=sum(l.cgst_paise for l in lines),
        sgst_paise=sum(l.sgst_paise for l in lines),
        total_paise=sum(l.line_total_paise for l in lines),
    )


def paise_to_rupees_str(paise: int) -> str:
    """Format paise as a rupee string for chat/PDF display, e.g. 24050 -> '240.50'."""
    rupees, remainder = divmod(abs(paise), 100)
    sign = "-" if paise < 0 else ""
    return f"{sign}{rupees}.{remainder:02d}"
