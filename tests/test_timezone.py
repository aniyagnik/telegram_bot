"""Regression test for the IST day-boundary bug: a sale made just after
midnight IST must attribute to the correct IST calendar day, even though
Bill.finalized_at is stored as naive UTC (datetime.utcnow()) and the test
runner's own system clock may be in any timezone."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.db.models import Bill, BillStatus

IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")


def test_sale_just_after_midnight_ist_attributes_to_correct_ist_day(isolated_db):
    import src.db.session as session_module
    import src.tools.analytics as analytics_module

    # 1:00 AM IST on 18 July 2026 == 7:30 PM UTC on 17 July 2026 (naive).
    # A naive `.date()` read of the stored UTC timestamp would say "17th" —
    # the wrong day from the shop's (IST) point of view.
    sale_ist = datetime(2026, 7, 18, 1, 0, tzinfo=IST)
    sale_utc_naive = sale_ist.astimezone(UTC).replace(tzinfo=None)
    assert sale_utc_naive.date() == date(2026, 7, 17), "sanity check on the naive-UTC trap itself"

    with session_module.get_session() as session:
        session.add(Bill(
            status=BillStatus.FINALIZED, payment_mode="cash",
            subtotal_paise=10000, cgst_paise=0, sgst_paise=0, total_paise=10000,
            finalized_at=sale_utc_naive, idempotency_key="ist-boundary-test",
        ))

    on_18th = analytics_module.close_day(date(2026, 7, 18))
    on_17th = analytics_module.close_day(date(2026, 7, 17))

    assert on_18th["bill_count"] == 1, "sale at 1 AM IST on the 18th must count toward the 18th"
    assert on_17th["bill_count"] == 0, "must not be misfiled under the previous UTC calendar day"


def test_day_bounds_span_exactly_24_ist_hours(isolated_db):
    import src.tools.analytics as analytics_module

    start, end = analytics_module._day_bounds(date(2026, 7, 18))
    assert (end - start).total_seconds() == 24 * 3600
    # Midnight IST on the 18th is 6:30 PM UTC on the 17th, not midnight UTC.
    assert start == datetime(2026, 7, 17, 18, 30)
