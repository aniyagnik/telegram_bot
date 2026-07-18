"""
Seeds a realistic Indian kirana catalog.

GST reality modeled here:
  - Loose/unbranded staples (loose atta, loose rice, loose dal, fresh produce)
    are 0% GST.
  - Packaged staples (branded atta, salt, packaged rice) are 5%.
  - Processed/FMCG foods (biscuits, noodles, butter) are typically 12%.
  - Detergents/soaps and other FMCG non-food are 18%.
HSN codes below are representative 4-digit chapter codes for a take-home;
a real deployment would use the exact 6/8-digit HSN per product.
"""
from dotenv import load_dotenv

load_dotenv()

from src.db.models import Product, UnitType
from src.db.session import SessionLocal, init_db

CATALOG = [
    # sku, name, unit, is_loose, cost_paise, mrp_paise, sell_paise, hsn, gst%, stock, reorder, pack_size_value, pack_size_unit, category
    ("AASHIRVAAD-ATTA-5KG", "Aashirvaad Atta 5kg", UnitType.PACKET, False, 21000, 24500, 24000, "1101", 5, 40, 10, None, None, "atta"),
    ("ATTA-LOOSE-KG", "Loose Atta (per kg)", UnitType.KG, True, 3200, 4000, 3800, "1101", 0, 80, 15, None, None, "atta"),
    ("TATA-SALT-1KG", "Tata Salt 1kg", UnitType.PACKET, False, 1800, 2200, 2100, "2501", 5, 60, 15, None, None, "salt"),
    ("AMUL-BUTTER-100G", "Amul Butter 100g", UnitType.PACKET, False, 5200, 6200, 6000, "0405", 12, 30, 10, None, None, "dairy"),
    ("FORTUNE-OIL-1L", "Fortune Sunflower Oil 1L", UnitType.PACKET, False, 14500, 16900, 16500, "1512", 5, 25, 8, None, None, "cooking oil"),
    ("MAGGI-70G", "Maggi 70g", UnitType.PACKET, False, 1100, 1400, 1400, "1902", 12, 100, 25, None, None, "noodles"),
    ("PARLE-G", "Parle-G", UnitType.PACKET, False, 800, 1000, 1000, "1905", 18, 120, 30, None, None, "biscuit"),
    ("SURF-EXCEL-1KG", "Surf Excel 1kg", UnitType.PACKET, False, 12000, 14500, 14000, "3402", 18, 20, 6, None, None, "detergent"),
    ("SUGAR-LOOSE-KG", "Loose Sugar (per kg)", UnitType.KG, True, 4000, 4800, 4600, "1701", 0, 100, 20, None, None, "sugar"),
    ("RICE-LOOSE-KG", "Loose Rice (per kg)", UnitType.KG, True, 4500, 5500, 5200, "1006", 0, 150, 25, None, None, "rice"),
    ("DAL-TOOR-LOOSE-KG", "Toor Dal Loose (per kg)", UnitType.KG, True, 11000, 13500, 13000, "0713", 0, 60, 15, None, None, "dal"),
    # Milk is the one product in this catalog where the owner's natural
    # unit (litres) differs from the fixed pack size (500ml) — pack_size_*
    # lets get_stock/add_item_to_bill ground that conversion in data.
    ("MILK-500ML", "Toned Milk 500ml", UnitType.ML, False, 2400, 2700, 2700, "0401", 5, 40, 15, 500, "ml", "dairy"),
]


def seed() -> None:
    init_db()
    session = SessionLocal()
    try:
        existing = {p.sku for p in session.query(Product.sku).all()}
        created = 0
        for (sku, name, unit, loose, cost, mrp, sell, hsn, gst, stock, reorder,
             pack_size_value, pack_size_unit, category) in CATALOG:
            if sku in existing:
                continue
            session.add(Product(
                sku=sku, name=name, unit_type=unit, is_loose=loose,
                cost_price_paise=cost, mrp_paise=mrp, sell_price_paise=sell,
                hsn_code=hsn, gst_slab_percent=gst,
                stock_qty=stock, reorder_level=reorder,
                pack_size_value=pack_size_value, pack_size_unit=pack_size_unit,
                category=category,
            ))
            created += 1
        session.commit()
        print(f"Seeded {created} new product(s); {len(existing)} already present.")
    finally:
        session.close()


if __name__ == "__main__":
    seed()
