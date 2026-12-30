"""Product lookup and savings for lookup_products and get_discounts.

Names are matched with product_aliases first, then by words (Bangla everyday words are
also tried in English, as POS product names are English), then a fuzzy search. A weak
match is NOT_SOLD or AMBIGUOUS, never a guess. Prices are always looked up by branch AND
product.

What may be said follows the POS price guide:
- DISCOUNT: on the branch's pricelist and below MRP -> MRP, Roshod price, saving, % off.
- PRICE: no pricelist -> the price only, no discount.
- PRICE_RANGE: no pricelist and packs in stock have different MRPs -> "X to Y taka".
- Pricelist price above MRP -> PRICE_CHECK (never called a discount; logged for the shop).
- Not in stock -> OUT_OF_STOCK.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher
from functools import lru_cache

from ..roshod.base import BranchPrice
from .money import num

FOUND, NOT_SOLD, OUT_OF_STOCK, AMBIGUOUS, UNAVAILABLE = "FOUND", "NOT_SOLD", "OUT_OF_STOCK", "AMBIGUOUS", "UNAVAILABLE"
PRICE_CHECK = "PRICE_CHECK"
DISCOUNT, PRICE, PRICE_RANGE = "DISCOUNT", "PRICE", "PRICE_RANGE"

log = logging.getLogger("callia.prices")

# Everyday Bangla (and romanised) words -> the English word used in POS product names.
_BN_EN = {
    "তেল": "oil", "tel": "oil", "সয়াবিন": "soyabean", "soyabin": "soyabean", "সরিষা": "mustard",
    "চিনি": "sugar", "chini": "sugar", "লবণ": "salt", "নুন": "salt", "lobon": "salt",
    "চাল": "rice", "chal": "rice", "আটা": "atta", "ময়দা": "maida", "সুজি": "suji",
    "ডাল": "dal|lentil", "daal": "dal", "মসুর": "masur|masoor|lentil", "মুগ": "mung|moong", "ছোলা": "chola|chickpea",
    "মিনিকেট": "miniket", "চিনিগুড়া": "chinigura", "নাজিরশাইল": "nazirshail", "পোলাও": "polao",
    "দুধ": "milk", "dudh": "milk", "গুঁড়া": "powder", "গুড়া": "powder", "চা": "tea", "cha": "tea",
    "কফি": "coffee", "বিস্কুট": "biscuit", "চিপস": "chips", "নুডলস": "noodles", "সেমাই": "semai",
    "সাবান": "soap", "saban": "soap", "শ্যাম্পু": "shampoo", "পেস্ট": "paste", "টুথপেস্ট": "toothpaste",
    "ব্রাশ": "brush", "ডিটারজেন্ট": "detergent", "গুঁড়োসাবান": "detergent", "হারপিক": "harpic",
    "মশলা": "masala", "মসলা": "masala", "হলুদ": "turmeric", "মরিচ": "chilli", "জিরা": "cumin",
    "ধনিয়া": "coriander", "ঘি": "ghee", "ডিম": "egg", "পেঁয়াজ": "onion", "রসুন": "garlic",
    "আদা": "ginger", "আলু": "potato", "তোয়ালে": "towel", "লুঙ্গি": "lungi", "স্যানিটারি": "sanitary",
    "ন্যাপকিন": "napkin", "ডায়াপার": "diaper", "ব্যাটারি": "battery", "মশার": "mosquito", "কয়েল": "coil",
    "জুস": "juice", "পানি": "water", "হ্যান্ডওয়াশ": "handwash", "লোশন": "lotion", "ক্রিম": "cream",
}

STRONG = 0.82  # fuzzy score that counts as a real match
WEAK = 0.6  # below this a product is not considered at all

_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_UNITS = {
    "লিটার": "l", "লি": "l", "litre": "l", "liter": "l", "ltr": "l", "l": "l",
    "কেজি": "kg", "কিলো": "kg", "kg": "kg", "kilo": "kg",
    "গ্রাম": "g", "gram": "g", "gm": "g", "g": "g",
    "মিলি": "ml", "ml": "ml",
}
# Counts such as "২টা" are quantities, not pack sizes, so pieces are not a unit here.
_PACK = re.compile(
    r"(\d+(?:\.\d+)?)\s*(" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + r")(?![a-z])"
)
_WORDS_HALF = {"আধা": "0.5", "হাফ": "0.5", "half": "0.5", "দেড়": "1.5", "আড়াই": "2.5"}


@lru_cache(maxsize=50000)
def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").lower().translate(_BN_DIGITS)
    for word, value in _WORDS_HALF.items():
        text = text.replace(word, value)
    # Drop punctuation and symbols only. (A regex like [^\w] would also delete Bangla vowel
    # signs such as ি, which Python does not count as word characters.)
    text = "".join(
        " " if unicodedata.category(ch)[0] in "PS" and ch != "." else ch for ch in text
    )
    return re.sub(r"\s+", " ", text).strip()


def parse_pack(text: str) -> tuple[Decimal, str] | None:
    """'১ লিটার' -> (1, 'l'); '500 gram' -> (500, 'g'). Kilo/litre normalised to g/ml."""
    m = _PACK.search(normalize(text))
    if not m:
        return None
    value, unit = Decimal(m.group(1)), _UNITS[m.group(2)]
    if unit == "kg":
        value, unit = value * 1000, "g"
    if unit == "l":
        value, unit = value * 1000, "ml"
    return value, unit


@lru_cache(maxsize=50000)
def _strip_pack(text: str) -> str:
    return re.sub(r"\s+", " ", _PACK.sub(" ", normalize(text))).strip()


@lru_cache(maxsize=50000)
def _tokens(text: str) -> tuple[str, ...]:
    return tuple(t for t in _strip_pack(text).split() if t)


@lru_cache(maxsize=200000)
def _token_hit(asked: str, token: str) -> bool:
    if asked == token:
        return True
    if len(asked) >= 4 and token.startswith(asked):
        return True
    return len(asked) >= 4 and len(token) >= 4 and SequenceMatcher(None, asked, token).ratio() >= 0.85


def _covered(asked_words: list[set[str]], name_tokens: tuple[str, ...]) -> bool:
    """Every word they said (in Bangla or its English form) is in the product name."""
    return bool(asked_words) and all(
        any(_token_hit(a, t) for a in options for t in name_tokens) for options in asked_words
    )


def product_pack(p: BranchPrice) -> tuple[Decimal, str] | None:
    return parse_pack(p.pack_size) or parse_pack(p.name_en) or parse_pack(p.name_bn)


@dataclass
class Candidate:
    price: BranchPrice
    score: float


def _score(asked: str, product: BranchPrice, aliases: list[str]) -> float:
    words = asked.split()
    asked_words = [{w, *_BN_EN.get(w, w).split("|")} for w in words]
    best = 0.0
    for alias in aliases:
        a = normalize(alias)
        if not a:
            continue
        if a == asked or (" " in a and a in asked) or a in words:
            best = max(best, 1.0)
    for name in {product.name_bn, product.name_en}:
        n = _strip_pack(name)
        if not n:
            continue
        if n == asked or (len(n) >= 3 and n in asked):
            best = max(best, 1.0)
        tokens = _tokens(name)
        if _covered(asked_words, tokens):
            # More specific names (fewer extra words) rank higher.
            best = max(best, 0.84 + 0.12 * min(1.0, len(words) / max(1, len(tokens))))
        if best < STRONG:
            sm = SequenceMatcher(None, asked, n)
            if sm.real_quick_ratio() >= WEAK and sm.quick_ratio() >= WEAK:
                best = max(best, sm.ratio())
    return best


def match(asked: str, prices: list[BranchPrice], aliases: dict[str, list[str]]) -> tuple[str, list[BranchPrice]]:
    """Return (FOUND, [product]) / (AMBIGUOUS, up to 3 choices) / (NOT_SOLD, [])."""
    core = _strip_pack(asked)
    if not core:
        return NOT_SOLD, []
    scored = [Candidate(p, _score(core, p, aliases.get(p.product_id, []))) for p in prices]
    strong = [c for c in scored if c.score >= STRONG]
    if not strong:
        weak = sorted((c for c in scored if c.score >= WEAK), key=lambda c: (not c.price.available, -c.score))
        if weak:
            return AMBIGUOUS, [c.price for c in weak[:3]]
        return NOT_SOLD, []

    pack = parse_pack(asked)
    if pack:
        sized = [c for c in strong if product_pack(c.price) == pack]
        if len(sized) == 1:
            return FOUND, [sized[0].price]
        if not sized:
            # They named a size this branch does not sell.
            return AMBIGUOUS, [c.price for c in sorted(strong, key=lambda c: (not c.price.available, -c.score))[:3]]
        strong = sized

    top = max(c.score for c in strong)
    best = [c for c in strong if c.score >= top - 0.05]
    if len(best) == 1:
        return FOUND, [best[0].price]
    in_stock = [c for c in best if c.price.available]
    if len(in_stock) == 1:
        return FOUND, [in_stock[0].price]  # only one of the close matches can be bought today
    if not in_stock:
        return FOUND, [max(best, key=lambda c: c.score).price]  # reported as OUT_OF_STOCK
    return AMBIGUOUS, [c.price for c in sorted(best, key=lambda c: (not c.price.available, -c.score))[:4]]


def quote(p: BranchPrice, quantity: int = 1) -> dict:
    """What Callia may say about one product, with all arithmetic done here."""
    out: dict = {"name_bn": p.display_bn, "roshod_price": num(p.roshod_price)}
    if p.has_discount:
        out.update(
            price_type=DISCOUNT,
            mrp=num(p.mrp),
            saving_each=num(p.saving),
            discount_percent=num(p.discount_pct),
        )
        if p.offer_ends:
            out["offer_ends"] = p.offer_ends.isoformat()
    elif p.price_range:
        low, high = p.price_range
        out.update(price_type=PRICE_RANGE, price_from=num(low), price_to=num(high), roshod_price=num(low))
    else:
        out.update(price_type=PRICE)
    if quantity > 1:
        out["quantity"] = quantity
        out["total_price"] = num(p.roshod_price * quantity)
    return out


def _choice(p: BranchPrice) -> dict:
    if not p.available:
        return {"name_bn": p.display_bn, "in_stock": False}
    if p.above_mrp:
        return {"name_bn": p.display_bn, "price_check": True}
    q = quote(p)
    return {k: v for k, v in q.items() if k in ("name_bn", "roshod_price", "mrp", "discount_percent", "price_from", "price_to")}


def lookup(items: list[dict], prices: list[BranchPrice], aliases: dict[str, list[str]]) -> dict:
    """Build the lookup_products reply. All arithmetic happens here."""
    out = []
    total = Decimal(0)
    total_price = Decimal(0)
    left_out: list[str] = []
    for item in items[:10]:
        asked = str(item.get("name") or "").strip()
        try:
            quantity = max(1, int(item.get("quantity") or 1))
        except (TypeError, ValueError):
            quantity = 1
        result, products = match(asked, prices, aliases)
        if result == FOUND:
            p = products[0]
            if not p.available:
                out.append({"asked": asked, "result": OUT_OF_STOCK, "name_bn": p.display_bn})
                continue
            if p.above_mrp:
                log.warning("not quoted, pricelist price above MRP: branch %s product %s %s",
                            p.branch_id, p.product_code or p.product_id, p.name_en)
                out.append({"asked": asked, "result": PRICE_CHECK, "name_bn": p.display_bn})
                left_out.append(p.display_bn)
                continue
            saving = p.saving * quantity
            total += saving
            if p.price_range:
                left_out.append(p.display_bn)
            else:
                total_price += p.roshod_price * quantity
            out.append({"asked": asked, "result": FOUND, "available": True, **quote(p, quantity),
                        "quantity": quantity, "saving": num(saving)})
        elif result == AMBIGUOUS:
            out.append({"asked": asked, "result": AMBIGUOUS, "choices": [_choice(p) for p in products]})
        else:
            out.append({"asked": asked, "result": NOT_SOLD})
    reply = {"items": out, "total_price": num(total_price), "total_saving": num(total)}
    if left_out:
        reply["total_left_out"] = left_out
    return reply


# Everyday items people buy most, said by name on every call: (label, search words in order).
STAPLES = [
    ("চাল", ["চাল"]),
    ("ডাল", ["মসুর ডাল", "ডাল"]),
    ("তেল", ["সয়াবিন তেল", "সয়াবিন", "সরিষার তেল"]),
    ("আটা", ["আটা"]),
    ("ময়দা", ["ময়দা"]),
]
_NOT_COOKING = ("coconut", "hair", "body", "baby", "olive", "massage")


def everyday_items(prices: list[BranchPrice], aliases: dict[str, list[str]]) -> list[dict]:
    """One in-stock product per staple (biggest discount first), never one priced above MRP."""
    out = []
    for label, words in STAPLES:
        for word in words:
            hits = [p for p in prices
                    if p.available and not p.above_mrp
                    and not any(k in (p.name_en or "").lower() for k in _NOT_COOKING)
                    and _score(word, p, aliases.get(p.product_id, [])) >= STRONG]
            if hits:
                best = min(hits, key=lambda p: (not p.has_discount, -(p.discount_pct or 0), p.roshod_price))
                keep = ("name_bn", "price_type", "roshod_price", "mrp", "saving_each", "discount_percent",
                        "price_from", "price_to")
                out.append({"item": label, **{k: v for k, v in quote(best).items() if k in keep}})
                break
    return out


def top_discounts(prices: list[BranchPrice], limit: int = 6) -> dict:
    """The biggest discounts at the branch today, among products in stock."""
    rows = [p for p in prices if p.available and p.has_discount]
    rows.sort(key=lambda p: (-(p.discount_pct or 0), -p.saving, p.name_en))
    if not rows:
        return {"result": "NONE"}
    return {"result": "OK", "items": [quote(p) for p in rows[:limit]]}
