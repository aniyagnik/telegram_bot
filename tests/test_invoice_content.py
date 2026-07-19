"""Regression test: a real test session flagged the invoice PDF showing no
GSTIN with just a bare '—' placeholder, which reads as something broke
rather than 'this hasn't been configured yet'. GSTIN is genuinely optional
for small unregistered shops, so this doesn't block generation — it just
needs to say plainly what's missing."""
from pypdf import PdfReader

from src.tools.billing import start_bill, add_item_to_bill
from src.tools.billing_finalize import finalize_bill
from src.tools.documents_invoice import generate_invoice_pdf
from src.tools.preferences import set_preference


def _finalized_bill(billing, finalize, sku="MAGGI-70G", qty=2, key="inv-content-test"):
    b = billing.start_bill()
    billing.add_item_to_bill(b["bill_id"], sku, qty)
    finalize.finalize_bill(b["bill_id"], "cash", idempotency_key=key)
    return b["bill_id"]


def test_invoice_shows_actionable_message_when_gstin_unset(isolated_db, tmp_path):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    bill_id = _finalized_bill(billing, finalize, key="gstin-unset")

    path = generate_invoice_pdf(bill_id, output_dir=str(tmp_path))
    text = PdfReader(path).pages[0].extract_text()

    assert "GSTIN: —" not in text
    assert "not provided" in text.lower()


def test_invoice_shows_real_gstin_and_address_when_set(isolated_db, tmp_path):
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    set_preference("shop_gstin", "07AAAAA0000A1Z5")
    set_preference("shop_address", "Shop 4, Main Market, Delhi")
    bill_id = _finalized_bill(billing, finalize, key="gstin-set")

    path = generate_invoice_pdf(bill_id, output_dir=str(tmp_path))
    text = PdfReader(path).pages[0].extract_text()

    assert "07AAAAA0000A1Z5" in text
    assert "Shop 4, Main Market, Delhi" in text
    assert "not provided" not in text.lower()


def test_invoice_shows_correct_hsn_codes_per_line(isolated_db, tmp_path):
    """Companion check alongside the GSTIN fix — confirms the earlier HSN
    fix is still intact (BillItem.hsn_code snapshotted, shown per line)."""
    billing = isolated_db["billing"]
    finalize = isolated_db["finalize"]
    bill_id = _finalized_bill(billing, finalize, sku="AASHIRVAAD-ATTA-5KG", qty=1, key="hsn-check")

    path = generate_invoice_pdf(bill_id, output_dir=str(tmp_path))
    text = PdfReader(path).pages[0].extract_text()

    assert "1101" in text  # Aashirvaad Atta's real HSN code
