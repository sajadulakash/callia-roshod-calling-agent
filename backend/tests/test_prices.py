"""POS price rules (Chainlink guide) without touching the real database."""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

from app.roshod.base import Branch
from app.roshod.chainlink import branch_name, row_to_price
from app.roshod.composite import SAMPLE_BRANCH_TO_SHOP, CompositeSource
from app.roshod.sample import SampleRoshodSource
from app.services import savings

SHOP = "SHOP1"


def row(name, listed, net=None, qty=5, lo=None, hi=None, code="P-1", ends=None):
    lo = lo if lo is not None else listed
    hi = hi if hi is not None else lo
    return {
        "product_id": code, "product_code": code, "product_name": name, "barcode": None,
        "listed_mrp": D(str(listed)), "net_price": D(str(net)) if net is not None else None,
        "above_mrp": (D(str(net)) > D(str(listed))) if net is not None else None,
        "price_source": "pricelist" if net is not None else "lot_mrp",
        "quote_price": D(str(net)) if net is not None else (D(str(lo)) if qty else None),
        "pricelist_code": "PL" if net is not None else None,
        "pricelist_name": "Discount list" if net is not None else None,
        "pricelist_ends": ends,
        "qty_available": D(qty), "min_lot_mrp": D(str(lo)) if qty else None, "max_lot_mrp": D(str(hi)) if qty else None,
    }


CATALOG = [
    row_to_price(SHOP, row("Aarong Dairy Ghee 100g", 205, 200, code="P-GHEE", ends=date(2026, 12, 31))),
    row_to_price(SHOP, row("Aci Aerosol Insect Spray 475Ml", 450, 400.48, code="P-ACI")),
    row_to_price(SHOP, row("Bashundhara Kitchen Towel", 85, None, lo=80, hi=85, code="P-TOWEL")),
    row_to_price(SHOP, row("Acnes Creamy Wash 50g", 395, None, code="P-ACNES")),
    row_to_price(SHOP, row("Aci Pure Salt 1Kg", 42, 40, code="P-SALT1")),
    row_to_price(SHOP, row("Molla Super Salt 1Kg", 45, 44, code="P-SALT2")),
    row_to_price(SHOP, row("Fresh Soybean Oil 1 Ltr", 190, 195, code="P-OIL")),  # above MRP
    row_to_price(SHOP, row("Bengal Sugar 1Kg Packet", 110, None, qty=0, code="P-SUGAR")),  # no stock
]


def find(name, qty=1):
    return savings.lookup([{"name": name, "quantity": qty}], CATALOG, {})["items"][0]


def test_discount_says_mrp_price_saving_and_percent():
    item = find("aarong ghee 100g", 2)
    assert item["result"] == "FOUND" and item["price_type"] == "DISCOUNT"
    assert (item["mrp"], item["roshod_price"], item["saving_each"], item["discount_percent"]) == (205, 200, 5, 2.4)
    assert item["saving"] == 10 and item["total_price"] == 400 and item["offer_ends"] == "2026-12-31"


def test_paisa_prices_are_kept_exact():
    item = find("aci aerosol")
    assert item["roshod_price"] == 400.48 and item["saving_each"] == 49.52 and item["discount_percent"] == 11.0


def test_no_pricelist_means_price_only_no_discount():
    item = find("acnes creamy wash")
    assert item["price_type"] == "PRICE" and item["roshod_price"] == 395
    assert "mrp" not in item and item["saving"] == 0


def test_lots_with_different_mrps_give_a_range():
    item = find("kitchen towel")
    assert item["price_type"] == "PRICE_RANGE" and (item["price_from"], item["price_to"]) == (80, 85)
    assert item["saving"] == 0


def test_price_above_mrp_is_never_a_discount():
    assert find("soybean oil 1 litre")["result"] == "PRICE_CHECK"
    assert all(i["name_bn"] != "Fresh Soybean Oil 1 Ltr" for i in savings.top_discounts(CATALOG)["items"])


def test_out_of_stock_is_not_offered():
    assert find("bengal sugar")["result"] == "OUT_OF_STOCK"


def test_bangla_word_finds_english_products():
    item = find("লবণ")  # two salts: ask which one
    assert item["result"] == "AMBIGUOUS" and len(item["choices"]) == 2
    assert {c["roshod_price"] for c in item["choices"]} == {40, 44}
    assert find("aci লবণ ১ কেজি")["name_bn"] == "Aci Pure Salt 1Kg"


def test_unknown_product_is_not_guessed():
    assert find("laptop")["result"] == "NOT_SOLD"


def test_top_discounts_in_stock_only_biggest_first():
    out = savings.top_discounts(CATALOG)
    names = [i["name_bn"] for i in out["items"]]
    assert names[0] == "Aci Aerosol Insect Spray 475Ml"  # 11% off
    assert set(names) == {"Aci Aerosol Insect Spray 475Ml", "Aarong Dairy Ghee 100g", "Aci Pure Salt 1Kg",
                          "Molla Super Salt 1Kg"}
    assert savings.top_discounts([CATALOG[3]]) == {"result": "NONE"}


def test_branch_names_are_readable():
    assert branch_name("ROSHOD-CCL-(HA-MEEM: CREATIVE COLLECTIONS LTD.)") == "Ha-Meem: Creative Collections Ltd."
    assert branch_name("ROSHOD-RUPSHI-(RUPSHI SHOWROOM)") == "Rupshi Showroom"
    assert branch_name("ROSHOD-NORP-(NORP KNIT UNIT-2)") == "Norp Knit Unit-2"


class FakePrices:
    async def ping(self):
        return True

    async def list_branches(self):
        return [Branch(SAMPLE_BRANCH_TO_SHOP["HAMIM"], "Ha-Meem", "SH-007"), Branch("OTHER", "Other", "SH-009")]

    async def catalog(self, shop_id):
        return CATALOG

    def prefetch(self, shop_id):
        pass


async def test_sample_employees_sit_in_real_shops():
    src = CompositeSource(SampleRoshodSource(), FakePrices(), SAMPLE_BRANCH_TO_SHOP)
    hamim = SAMPLE_BRANCH_TO_SHOP["HAMIM"]
    assert (await src.get_employee("E2")).branch_id == hamim
    listed = await src.list_employees(hamim)
    assert listed.total == 5 and all(e.branch_id == hamim for e in listed.items)
    assert (await src.list_employees("OTHER")).total == 0
    purchases = await src.get_purchases("E2", None, None)
    assert purchases and all(p.branch_id == hamim for p in purchases)
    page = await src.list_prices(hamim, "salt", 1, 50, in_stock=True)
    assert page.total == 2


async def test_prices_stay_ready_during_a_long_call(monkeypatch):
    """An expired copy is served at once and refreshed in the background (never mid-call waits)."""
    import asyncio

    from app.roshod import chainlink

    src = chainlink.ChainlinkPrices("postgresql://u:p@localhost/db", cache_seconds=120)
    loads = []

    async def fake_fetch(sql, *args, **kw):
        loads.append(args)
        return []

    monkeypatch.setattr(src, "_fetch", fake_fetch)
    clock = [1000.0]
    monkeypatch.setattr(chainlink.time, "monotonic", lambda: clock[0])
    await src.catalog("S1")
    assert len(loads) == 1
    clock[0] += 200  # older than 2 minutes, younger than 5: served at once, refreshed behind
    await src.catalog("S1")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert len(loads) == 2
    clock[0] += 400  # far too old: loaded before answering
    await src.catalog("S1")
    assert len(loads) == 3


def test_everyday_items_pick_one_cooking_product_each_never_above_mrp():
    catalog = [
        row_to_price(SHOP, row("Shukran Miniket Rice 5Kg", 450, 420, code="P-RICE")),
        row_to_price(SHOP, row("Pran Banga Moshur Dal 1kg", 130, 124, code="P-DAL")),
        row_to_price(SHOP, row("Jui Pure Coconut Oil 200ml", 150, 120, code="P-COCO")),  # hair oil, not cooking
        row_to_price(SHOP, row("Rupchanda Soyabean Oil 1 Ltr", 190, 195, code="P-SOY1")),  # above MRP
        row_to_price(SHOP, row("Teer Soyabean Oil 2 Ltr", 380, 370, code="P-SOY2")),
        row_to_price(SHOP, row("Ifad Atta 2Kg", 140, 133, code="P-ATTA")),
    ]
    items = {i["item"]: i for i in savings.everyday_items(catalog, {})}
    assert set(items) == {"চাল", "ডাল", "তেল", "আটা"}  # no ময়দা in this shop
    assert items["তেল"]["roshod_price"] == 370 and items["তেল"]["price_type"] == "DISCOUNT"
    assert items["ডাল"]["mrp"] == 130 and items["ডাল"]["roshod_price"] == 124
