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

    cost_price_paise = Column(Integer, nullable=False)
    mrp_paise = Column(Integer, nullable=False)
    sell_price_paise = Column(Integer, nullable=False)

    hsn_code = Column(String(16), nullable=False)
    gst_slab_percent = Column(Float, nullable=False)  # 0, 5, 12, 18 ...

    stock_qty = Column(Float, nullable=False, default=0.0)
    reorder_level = Column(Float, nullable=False, default=0.0)

    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Bill(Base):
    __tablename__ = "bills"

    id = Column(Integer, primary_key=True)
    status = Column(SAEnum(BillStatus), nullable=False, default=BillStatus.DRAFT)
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
    qty = Column(Float, nullable=False)
    unit_price_paise = Column(Integer, nullable=False)
    gst_slab_percent = Column(Float, nullable=False)

    line_subtotal_paise = Column(Integer, nullable=False)
    cgst_paise = Column(Integer, nullable=False)
    sgst_paise = Column(Integer, nullable=False)
    line_total_paise = Column(Integer, nullable=False)

    bill = relationship("Bill", back_populates="items")
