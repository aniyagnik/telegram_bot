"""
SQLAlchemy models for the kirana store.

Design notes:
- All monetary values are stored as integer paise (1 rupee = 100 paise) to
  avoid floating point rounding bugs in GST math. Tools convert to/from
  rupees only at the presentation layer (chat replies, PDF, PPTX).
- Quantities are stored as REAL/Numeric because loose items (kg, litre) are
  fractional.
"""
from datetime import datetime
from enum import Enum

from sqlalchemy import (
    Boolean, Column, DateTime, Enum as SAEnum, Float, ForeignKey, Integer,
    String, UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class UnitType(str, Enum):
    KG = "kg"
    G = "g"
    LITRE = "litre"
    ML = "ml"
    PACKET = "packet"
    DOZEN = "dozen"
    PIECE = "piece"


class BillStatus(str, Enum):
    DRAFT = "draft"
    FINALIZED = "finalized"
    VOID = "void"


class Product(Base):
    __tablename__ = "products"

    id = Column(Integer, primary_key=True)
    sku = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    unit_type = Column(SAEnum(UnitType), nullable=False)
    is_loose = Column(Boolean, default=False, nullable=False)
    # For a packaged product whose pack itself is measured in a
    # weight/volume (e.g. milk sold in fixed 500ml packs — unit_type=ml,
    # is_loose=False), pack_size_value/pack_size_unit records "one countable
    # unit of this product = 500 ml". This lets a quantity the owner states
    # in a DIFFERENT unit (e.g. "1 litre of milk") be converted deterministically
    # to the correct whole-pack count (1000ml / 500ml = 2 packs) instead of
    # relying on the model to infer the pack size from the product's name
    # text and do the arithmetic itself — a real test showed that silently
    # failing ("1 litre" landed as +1 pack instead of +2).
    # None for products with no such conversion need (loose bulk items, or
    # packaged items already counted in their own natural unit like "packet").
    pack_size_value = Column(Float, nullable=True)
    pack_size_unit = Column(String(16), nullable=True)

    cost_price_paise = Column(Integer, nullable=False)
    mrp_paise = Column(Integer, nullable=False)
    sell_price_paise = Column(Integer, nullable=False)

    hsn_code = Column(String(16), nullable=False)
    gst_slab_percent = Column(Float, nullable=False)  # 0, 5, 12, 18 ...
    # Category/type tag (e.g. "biscuit", "dairy", "staple", "cleaning") so
    # get_stock can match a category word the owner uses instead of a brand
    # name — e.g. "biscuit" has zero string overlap with "Parle-G", so a
    # plain substring match can never find it without this. Previously this
    # only "worked" when the model's own general knowledge happened to
    # recall that Parle-G is a biscuit brand, which is exactly why it
    # worked in one test session and silently didn't in another — an LLM's
    # world knowledge isn't a reliable substitute for real catalog data.
    category = Column(String(32), nullable=True)

    stock_qty = Column(Float, nullable=False, default=0.0)
    reorder_level = Column(Float, nullable=False, default=0.0)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Bill(Base):
    __tablename__ = "bills"

    id = Column(Integer, primary_key=True)
    status = Column(SAEnum(BillStatus), nullable=False, default=BillStatus.DRAFT)
    chat_id = Column(Integer, nullable=True, index=True)  # Telegram chat this draft belongs to
    payment_mode = Column(String(16), nullable=True)  # cash / upi / card
    payment_ref = Column(String(128), nullable=True)

    subtotal_paise = Column(Integer, nullable=False, default=0)
    cgst_paise = Column(Integer, nullable=False, default=0)
    sgst_paise = Column(Integer, nullable=False, default=0)
    total_paise = Column(Integer, nullable=False, default=0)

    idempotency_key = Column(String(128), unique=True, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)
    finalized_at = Column(DateTime, nullable=True)

    items = relationship("BillItem", back_populates="bill", cascade="all, delete-orphan")


class BillItem(Base):
    __tablename__ = "bill_items"
    __table_args__ = (UniqueConstraint("bill_id", "sku", name="uq_bill_sku"),)

    id = Column(Integer, primary_key=True)
    bill_id = Column(Integer, ForeignKey("bills.id"), nullable=False)
    sku = Column(String(64), nullable=False)
    name_snapshot = Column(String(128), nullable=False)
    hsn_code = Column(String(16), nullable=False)
    qty = Column(Float, nullable=False)
    unit_price_paise = Column(Integer, nullable=False)
    gst_slab_percent = Column(Float, nullable=False)

    line_subtotal_paise = Column(Integer, nullable=False)
    cgst_paise = Column(Integer, nullable=False)
    sgst_paise = Column(Integer, nullable=False)
    line_total_paise = Column(Integer, nullable=False)

    bill = relationship("Bill", back_populates="items")


class KhataAccount(Base):
    """One credit ledger account per customer. Balance is what the customer
    OWES the shop (positive = they owe money)."""
    __tablename__ = "khata_accounts"

    id = Column(Integer, primary_key=True)
    customer_name = Column(String(128), unique=True, nullable=False, index=True)
    balance_paise = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class KhataTransaction(Base):
    """Append-only audit trail for every charge/payment against a khata
    account, so a balance can always be reconstructed/reconciled."""
    __tablename__ = "khata_transactions"

    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("khata_accounts.id"), nullable=False)
    txn_type = Column(String(16), nullable=False)  # "charge" | "payment"
    amount_paise = Column(Integer, nullable=False)
    ref_bill_id = Column(Integer, ForeignKey("bills.id"), nullable=True)
    note = Column(String(256), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)


class StockLedgerEntry(Base):
    """Append-only audit trail for every stock movement, independent of the
    products.stock_qty running total. Lets us reconcile stock discrepancies
    and debug concurrency issues after the fact."""
    __tablename__ = "stock_ledger"

    id = Column(Integer, primary_key=True)
    sku = Column(String(64), nullable=False, index=True)
    delta_qty = Column(Float, nullable=False)  # positive = stock in, negative = stock out
    reason = Column(String(32), nullable=False)  # "receive" | "sale" | "correction"
    ref_bill_id = Column(Integer, ForeignKey("bills.id"), nullable=True)
    note = Column(String(256), nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)


class OwnerPreference(Base):
    """Durable owner preferences (default payment mode, preferred brand,
    shop name/GSTIN for invoices). Lives outside conversation context —
    read via a tool call at the start of every session so it survives
    a `/new chat`."""
    __tablename__ = "owner_preferences"

    key = Column(String(64), primary_key=True)
    value = Column(String(256), nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ProcessedMessage(Base):
    """Idempotency guard for Telegram update redelivery. Any tool call that
    must not run twice (finalize_bill, settle_khata) is keyed off the
    Telegram update_id via idempotency_key on the target row, and this
    table records the outcome so retries return the cached result instead
    of re-executing."""
    __tablename__ = "processed_messages"

    telegram_update_id = Column(String(64), primary_key=True)
    result_summary = Column(String(512), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

