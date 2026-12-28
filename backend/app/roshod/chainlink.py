"""Branches and today's prices from the Chainlink POS database (read-only, ANALYST_RO_URL).

Follows "POS prices for the calling agent" (Chainlink developer guide, 23 Dec 2026):
- Always per shop. A pricelist applies only at shops linked in pos_pricelist_shops.
- Only active lists that are in date today (is_active alone is not enough).
- One price per product: same tie-break as the till.
- No list: the price is the lot MRP in stock, with no discount.
- Stock only from the shop's sellable location (code ending /STOCK).
- Clearance (lot) prices, promotions and points are left out on purpose.

Each shop's list is read once and kept for PRICE_CACHE_SECONDS (a few minutes at most),
because pricelists change during the day.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from decimal import Decimal

import asyncpg

from .base import Branch, BranchPrice, RoshodUnavailable

log = logging.getLogger("callia.chainlink")

# Roshod branches are the chain's shops (not warehouses).
BRANCHES_SQL = """
SELECT id, code, name, city
FROM shops
WHERE chain = 'roshod'
  AND is_warehouse = false
  AND deactivated_at IS NULL
  AND approved_at IS NOT NULL
ORDER BY code
"""

# The guide's query, with the shop as bound parameter $1.
PRICES_SQL = """
WITH list_price AS (
  SELECT DISTINCT ON (l.product_id)
         l.product_id, pl.id AS pricelist_id, pl.code AS pricelist_code,
         pl.name AS pricelist_name, pl.effective_to AS pricelist_ends, l.price
  FROM pos_pricelist_lines l
  JOIN pos_pricelists pl ON pl.id = l.pricelist_id
  JOIN pos_pricelist_shops ps ON ps.pricelist_id = pl.id
  WHERE pl.is_active = true
    AND ps.shop_id = $1
    AND (pl.effective_from IS NULL OR pl.effective_from <= CURRENT_DATE)
    AND (pl.effective_to IS NULL OR pl.effective_to >= CURRENT_DATE)
  ORDER BY l.product_id, pl.effective_from DESC NULLS LAST, pl.created_at DESC, pl.id
),
shop_stock AS (
  SELECT s.product_id,
         SUM(s.qty_on_hand - s.qty_reserved) AS qty_available,
         MIN(sl.mrp) AS min_lot_mrp,
         MAX(sl.mrp) AS max_lot_mrp
  FROM stock s
  JOIN stock_locations loc ON loc.id = s.location_id
                          AND loc.shop_id = $1
                          AND loc.code LIKE '%/STOCK'
  LEFT JOIN stock_lots sl ON sl.id = s.lot_id
  WHERE s.qty_on_hand - s.qty_reserved > 0
  GROUP BY s.product_id
)
SELECT p.id AS product_id, p.code AS product_code, pd.name AS product_name, pd.barcode,
       pd.mrp AS listed_mrp,
       lp.price AS net_price,
       (lp.price > pd.mrp) AS above_mrp,
       CASE WHEN lp.price IS NOT NULL THEN 'pricelist' ELSE 'lot_mrp' END AS price_source,
       COALESCE(lp.price, st.min_lot_mrp) AS quote_price,
       lp.pricelist_code, lp.pricelist_name, lp.pricelist_ends,
       COALESCE(st.qty_available, 0) AS qty_available,
       st.min_lot_mrp, st.max_lot_mrp
FROM products p
JOIN product_details pd ON pd.id = p.details_id
JOIN product_availability pa ON pa.product_id = p.id
                            AND pa.shop_id = $1
                            AND pa.deactivated_at IS NULL
LEFT JOIN list_price lp ON lp.product_id = p.id
LEFT JOIN shop_stock st ON st.product_id = p.id
WHERE p.approved_at IS NOT NULL
  AND p.deactivated_at IS NULL
ORDER BY pd.name
"""

_INNER = re.compile(r"\((.*)\)\s*$")


def branch_name(raw: str) -> str:
    """'ROSHOD-CCL-(HA-MEEM: CREATIVE COLLECTIONS LTD.)' -> 'Ha-Meem: Creative Collections Ltd.'"""
    m = _INNER.search(raw or "")
    inner = (m.group(1) if m else raw or "").strip()
    return " ".join(w if any(c.isdigit() for c in w) and w.isupper() and len(w) <= 3 else w.title()
                    for w in inner.split())


def _dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def row_to_price(shop_id: str, r) -> BranchPrice:
    listed = r["listed_mrp"]
    quote = r["quote_price"]
    qty = Decimal(r["qty_available"] or 0)
    mrp = Decimal(listed) if listed is not None else Decimal(quote or 0)
    return BranchPrice(
        branch_id=shop_id,
        product_id=str(r["product_id"]),
        name_bn=r["product_name"] or "",
        name_en=r["product_name"] or "",
        pack_size="",
        mrp=mrp,
        roshod_price=Decimal(quote) if quote is not None else mrp,
        # Out of stock means "do not offer it"; a product with no price at all cannot be quoted.
        available=qty > 0 and quote is not None,
        product_code=r["product_code"] or "",
        price_source=r["price_source"],
        above_mrp=bool(r["above_mrp"]),
        min_lot_mrp=r["min_lot_mrp"],
        max_lot_mrp=r["max_lot_mrp"],
        qty_available=qty,
        offer_name=r["pricelist_name"] or "",
        offer_ends=r["pricelist_ends"],
    )


# A kept price list older than this is never quoted (the POS guide allows a few minutes).
STALE_SECONDS = 300

class ChainlinkPrices:
    def __init__(self, url: str, cache_seconds: float = 120, timeout: float = 8) -> None:
        if not url:
            raise RuntimeError("PRICE_SOURCE=chainlink needs ANALYST_RO_URL in .env.")
        self._dsn = _dsn(url)
        self._cache_seconds = cache_seconds
        self._refreshing: set[str] = set()
        self._timeout = timeout
        self._pool: asyncpg.Pool | None = None
        self._pool_lock = asyncio.Lock()
        self._catalogs: dict[str, tuple[float, list[BranchPrice]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._branches: tuple[float, list[Branch]] | None = None

    async def _get_pool(self) -> asyncpg.Pool:
        async with self._pool_lock:
            if self._pool is None:
                self._pool = await asyncpg.create_pool(
                    self._dsn, min_size=0, max_size=3, timeout=self._timeout, command_timeout=self._timeout,
                    server_settings={"default_transaction_read_only": "on", "application_name": "callia"},
                )
            return self._pool

    async def _fetch(self, sql: str, *args):
        try:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True):
                    return await conn.fetch(sql, *args)
        except Exception as exc:  # noqa: BLE001  any failure means "prices unavailable"
            log.warning("Chainlink read failed: %s", type(exc).__name__)
            raise RoshodUnavailable(f"price database: {type(exc).__name__}") from exc

    async def fetch(self, sql: str, *args, timeout: float = 60):
        """Read-only query for longer jobs (e.g. the credit sync), with its own timeout."""
        try:
            pool = await self._get_pool()
            async with pool.acquire() as conn:
                async with conn.transaction(readonly=True):
                    return await conn.fetch(sql, *args, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            log.warning("Chainlink read failed: %s", type(exc).__name__)
            raise RoshodUnavailable(f"price database: {type(exc).__name__}") from exc

    async def ping(self) -> bool:
        try:
            await self._fetch("SELECT 1")
            return True
        except RoshodUnavailable:
            return False

    async def list_branches(self) -> list[Branch]:
        now = time.monotonic()
        if self._branches and now - self._branches[0] < 600:
            return self._branches[1]
        rows = await self._fetch(BRANCHES_SQL)
        branches = [Branch(r["id"], branch_name(r["name"]), " · ".join(x for x in (r["code"], r["city"]) if x),
                           r["code"] or "")
                    for r in rows]
        self._branches = (now, branches)
        return branches

    async def catalog(self, shop_id: str) -> list[BranchPrice]:
        """Every product sold at this shop, priced for today (kept for a few minutes).

        Up to STALE_SECONDS old, the kept copy is returned at once and refreshed in the
        background, so a long call never waits for a reload mid-conversation.
        """
        hit = self._catalogs.get(shop_id)
        if hit:
            age = time.monotonic() - hit[0]
            if age < self._cache_seconds:
                return hit[1]
            if age < STALE_SECONDS:
                self.prefetch(shop_id)
                return hit[1]
        return await self._load(shop_id)

    async def _load(self, shop_id: str) -> list[BranchPrice]:
        lock = self._locks.setdefault(shop_id, asyncio.Lock())
        async with lock:
            hit = self._catalogs.get(shop_id)
            if hit and time.monotonic() - hit[0] < self._cache_seconds:
                return hit[1]
            rows = await self._fetch(PRICES_SQL, shop_id)
            items = [row_to_price(shop_id, r) for r in rows]
            for p in items:
                if p.above_mrp:
                    log.info("price above MRP at %s: %s (%s)", shop_id, p.product_code, p.name_en)
            self._catalogs[shop_id] = (time.monotonic(), items)
            return items

    def prefetch(self, shop_id: str) -> None:
        """Start loading a shop's prices in the background (e.g. when a call is answered)."""
        hit = self._catalogs.get(shop_id)
        if hit and time.monotonic() - hit[0] < self._cache_seconds * 0.75:
            return

        if shop_id in self._refreshing:
            return
        self._refreshing.add(shop_id)

        async def run() -> None:
            try:
                await self._load(shop_id)
            except RoshodUnavailable:
                pass
            finally:
                self._refreshing.discard(shop_id)

        asyncio.get_running_loop().create_task(run())

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
