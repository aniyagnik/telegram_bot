"""Regression test: a real test session found the bot inconsistently
recognizing Parle-G as a 'biscuit' — it worked once (the model's own
world knowledge happened to supply the connection) and failed once
(same query, no connection made). Since 'biscuit' has zero string overlap
with 'Parle-G', a name/sku substring match can never find it reliably;
category data makes this deterministic instead of luck-of-the-model."""


def test_category_query_finds_product_with_no_name_overlap(isolated_db):
    inventory = isolated_db["inventory"]
    results = inventory.get_stock("biscuit")
    assert len(results) == 1
    assert results[0]["sku"] == "PARLE-G"


def test_category_query_can_match_multiple_products(isolated_db):
    inventory = isolated_db["inventory"]
    results = inventory.get_stock("dairy")
    skus = {r["sku"] for r in results}
    assert skus == {"AMUL-BUTTER-100G", "MILK-500ML"}


def test_name_matching_still_works_alongside_category(isolated_db):
    inventory = isolated_db["inventory"]
    results = inventory.get_stock("sugar")
    assert any(r["sku"] == "SUGAR-LOOSE-KG" for r in results)
