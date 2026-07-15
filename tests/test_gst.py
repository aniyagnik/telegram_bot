"""Unit tests for GST correctness — the pure calc engine, no DB needed."""
from src.tools.gst import compute_bill_tax, compute_line_tax, paise_to_rupees_str


def test_zero_percent_slab_has_no_tax():
    line = compute_line_tax(unit_price_paise=4600, qty=2, gst_slab_percent=0)
    assert line.cgst_paise == 0
    assert line.sgst_paise == 0
    assert line.line_total_paise == line.line_subtotal_paise == 9200


def test_five_percent_slab_splits_evenly_into_cgst_sgst():
    line = compute_line_tax(unit_price_paise=24000, qty=1, gst_slab_percent=5)
    assert line.line_subtotal_paise == 24000
    assert line.cgst_paise == 600  # 2.5% of 24000
    assert line.sgst_paise == 600
    assert line.line_total_paise == 25200


def test_line_wise_rounding_then_summed_matches_manual_calc():
    """Confirms the documented rounding rule: round each line, then sum —
    not round-the-grand-total-only, which would drift for odd fractions
    like 12% on an odd unit price."""
    l1 = compute_line_tax(unit_price_paise=1400, qty=6, gst_slab_percent=12)  # Maggi x6
    l2 = compute_line_tax(unit_price_paise=1000, qty=3, gst_slab_percent=18)  # Parle-G x3

    # Manually compute expected values to cross-check the engine.
    subtotal1, gst1 = 8400, 8400 * 0.12
    subtotal2, gst2 = 3000, 3000 * 0.18
    assert l1.line_subtotal_paise == subtotal1
    assert l1.cgst_paise + l1.sgst_paise == round(gst1)
    assert l2.line_subtotal_paise == subtotal2
    assert l2.cgst_paise + l2.sgst_paise == round(gst2)

    bill = compute_bill_tax([l1, l2])
    assert bill.subtotal_paise == subtotal1 + subtotal2
    assert bill.total_paise == l1.line_total_paise + l2.line_total_paise


def test_paise_to_rupees_formatting():
    assert paise_to_rupees_str(25200) == "252.00"
    assert paise_to_rupees_str(605) == "6.05"
    assert paise_to_rupees_str(-150) == "-1.50"
    assert paise_to_rupees_str(0) == "0.00"


def test_rejects_invalid_inputs():
    import pytest
    with pytest.raises(ValueError):
        compute_line_tax(unit_price_paise=-100, qty=1, gst_slab_percent=5)
    with pytest.raises(ValueError):
        compute_line_tax(unit_price_paise=100, qty=0, gst_slab_percent=5)
    with pytest.raises(ValueError):
        compute_line_tax(unit_price_paise=100, qty=1, gst_slab_percent=-5)
