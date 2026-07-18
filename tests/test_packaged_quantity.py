"""Regression test for a real data-integrity bug: nothing previously
rejected a fractional quantity for a packaged/countable product, which let
stock drift to a nonsensical value (a real transcript showed Amul Butter's
stock at 27.5 packets — physically meaningless for a product sold in
whole 100g packets)."""
import pytest


def test_fractional_qty_rejected_for_packaged_product(isolated_db):
    billing = isolated_db["billing"]
    b = billing.start_bill()
    with pytest.raises(billing.BillingError, match="whole"):
        billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 2.5)


def test_fractional_qty_rejected_on_edit_for_packaged_product(isolated_db):
    billing = isolated_db["billing"]
    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 2)
    with pytest.raises(billing.BillingError, match="whole"):
        billing.edit_item_qty(b["bill_id"], "AMUL-BUTTER-100G", 3.5)


def test_whole_number_qty_still_works_for_packaged_product(isolated_db):
    billing = isolated_db["billing"]
    b = billing.start_bill()
    result = billing.add_item_to_bill(b["bill_id"], "AMUL-BUTTER-100G", 2)
    assert result["items"][0]["qty"] == 2


def test_fractional_qty_still_allowed_for_loose_product(isolated_db):
    """Loose products (sold by weight/volume) must be unaffected — 1.5kg
    of sugar is completely normal and must keep working."""
    billing = isolated_db["billing"]
    b = billing.start_bill()
    result = billing.add_item_to_bill(b["bill_id"], "SUGAR-LOOSE-KG", 1.5)
    assert result["items"][0]["qty"] == 1.5
