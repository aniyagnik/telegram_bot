"""
Analytics skill — read-only aggregation over finalized bills. Used both for
chat replies ("today's sales?") and as the data source for the PPTX deck.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta

from src.db.models import Bill, BillItem, BillStatus
from src.db.session import get_session


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime(day.year, day.month, day.day)
    return start, start + timedelta(days=1)


def sales_summary(start_date: date, end_date: date) -> dict:
    """Aggregate finalized bills in [start_date, end_date] inclusive."""
    start_dt, _ = _day_bounds(start_date)
    _, end_dt = _day_bounds(end_date)

    with get_session() as session:
        bills = session.query(Bill).filter(
            Bill.status == BillStatus.FINALIZED,
            Bill.finalized_at >= start_dt,
            Bill.finalized_at < end_dt,
        ).all()

        by_payment_mode: dict[str, int] = defaultdict(int)
        item_qty: dict[str, float] = defaultdict(float)
        item_revenue: dict[str, int] = defaultdict(int)
        subtotal = cgst = sgst = total = 0

        for bill in bills:
            by_payment_mode[bill.payment_mode or "unknown"] += bill.total_paise
            subtotal += bill.subtotal_paise
            cgst += bill.cgst_paise
            sgst += bill.sgst_paise
            total += bill.total_paise
            for item in bill.items:
                item_qty[item.name_snapshot] += item.qty
                item_revenue[item.name_snapshot] += item.line_total_paise

        top_items = sorted(item_revenue.items(), key=lambda kv: kv[1], reverse=True)[:5]

        return {
            "bill_count": len(bills),
            "subtotal_rupees": subtotal / 100,
            "cgst_rupees": cgst / 100,
            "sgst_rupees": sgst / 100,
            "total_tax_rupees": (cgst + sgst) / 100,
            "total_revenue_rupees": total / 100,
            "by_payment_mode_rupees": {k: v / 100 for k, v in by_payment_mode.items()},
            "top_items": [
                {"name": name, "qty_sold": item_qty[name], "revenue_rupees": rev / 100}
                for name, rev in top_items
            ],
        }


def close_day(day: date | None = None) -> dict:
    """'today's sales?' / 'close the day' — same aggregation, single-day
    window, framed as an end-of-day report."""
    day = day or date.today()
    summary = sales_summary(day, day)
    return {"date": day.isoformat(), **summary}
