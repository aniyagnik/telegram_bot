"""
Analytics skill — read-only aggregation over finalized bills. Used both for
chat replies ("today's sales?") and as the data source for the PPTX deck.
"""
from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from src.db.models import Bill, BillItem, BillStatus
from src.db.session import get_session

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")


def _today_ist() -> date:
    """The shop's 'today' — IST, not the server's local/system time. Every
    PaaS default and every plain Docker base image runs in UTC, so without
    this a shop in India would see 'today' flip over 5.5 hours early."""
    return datetime.now(IST).date()


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    """[start, end) for the given IST calendar day, converted to naive UTC
    — matching how Bill.finalized_at is actually stored (datetime.utcnow(),
    naive, in billing_finalize.py). Without this conversion, a sale made at,
    say, 1:00 AM IST (7:30 PM UTC the previous day) would be filtered into
    the WRONG day's close_day/sales_summary on a UTC server: the naive
    comparison would silently misfile roughly 12:00 AM-5:30 AM IST of
    every day under the previous calendar day instead."""
    start_ist = datetime(day.year, day.month, day.day, tzinfo=IST)
    end_ist = start_ist + timedelta(days=1)
    return start_ist.astimezone(UTC).replace(tzinfo=None), end_ist.astimezone(UTC).replace(tzinfo=None)


def resolve_date_range(range_keyword: str) -> tuple[date, date]:
    """Deterministic date-range resolution for common relative terms, so
    the model never has to compute "this week" or "today" via its own date
    arithmetic — a real test session showed that going wrong by over a
    year and a half (the model had no grounding for the current date at
    all and produced a wildly incorrect guess for 'this week'). Every
    range here is anchored to _today_ist(), the actual current date read
    from the system clock, never anything the model supplies itself."""
    today = _today_ist()
    keyword = range_keyword.strip().lower()
    if keyword == "today":
        return today, today
    if keyword == "yesterday":
        y = today - timedelta(days=1)
        return y, y
    if keyword == "this_week":
        start = today - timedelta(days=today.weekday())  # Monday of this week
        return start, today
    if keyword == "last_7_days":
        return today - timedelta(days=6), today
    if keyword == "this_month":
        return today.replace(day=1), today
    raise ValueError(
        f"Unknown range '{range_keyword}' — use today/yesterday/this_week/last_7_days/this_month, "
        f"or pass explicit start_date/end_date for a custom range."
    )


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


def list_bills(start_date: date, end_date: date) -> list[dict]:
    """Every individual finalized bill in [start_date, end_date] inclusive,
    newest first — line-level detail for callers (like the analysis deck's
    per-purchase slide) that need each transaction, not just the aggregated
    totals sales_summary() returns."""
    start_dt, _ = _day_bounds(start_date)
    _, end_dt = _day_bounds(end_date)

    with get_session() as session:
        bills = session.query(Bill).filter(
            Bill.status == BillStatus.FINALIZED,
            Bill.finalized_at >= start_dt,
            Bill.finalized_at < end_dt,
        ).order_by(Bill.finalized_at.desc()).all()

        return [
            {
                "id": bill.id,
                # finalized_at is stored naive-UTC (see _day_bounds above) —
                # attach UTC explicitly before converting so the owner sees
                # the shop's actual IST wall-clock time, not the raw UTC one.
                "finalized_at_ist": bill.finalized_at.replace(tzinfo=UTC).astimezone(IST),
                "payment_mode": bill.payment_mode or "unknown",
                "items": [
                    {"name": item.name_snapshot, "qty": item.qty}
                    for item in bill.items
                ],
                "total_rupees": bill.total_paise / 100,
            }
            for bill in bills
        ]


def close_day(day: date | None = None) -> dict:
    """'today's sales?' / 'close the day' — same aggregation, single-day
    window, framed as an end-of-day report."""
    day = day or _today_ist()
    summary = sales_summary(day, day)
    return {"date": day.isoformat(), **summary}
