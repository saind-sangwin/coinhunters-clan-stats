"""Public listing snapshots from the CoinHunters market."""

from decimal import Decimal, InvalidOperation
import time
from .common import MonitorError
from .shelters import condo_level
from .contributions import get

TYPES = {
    "condo": ("condo",),
    "chip": ("chip",),
    "box": ("jewelBox", "dungeonSeasonChest", "pyramidChest"),
}
RARITIES = {
    "common": "Обычная",
    "uncommon": "Необычная",
    "rare": "Редкая",
    "epic": "Эпическая",
    "legendary": "Легендарная",
    "mythic": "Мифическая",
}
# Tier names follow the current game's chest-tier labels (epic = Silver Case).
CHESTS = {
    "wooden": "Деревянный",
    "epic": "Серебряный",
    "legendary": "Эпический",
    "champion": "Чемпионский",
}
PYRAMIDS = {
    "grey": "Серый",
    "scarab": "Скарабей",
    "anubis": "Анубис",
    "pharaoh": "Фараон",
}


def price(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("Invalid price")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid price") from None
    if (
        not number.is_finite()
        or not 0 < number <= 9_007_199_254_740_991
        or number.as_tuple().exponent < -8
    ):
        raise ValueError("Invalid price")
    if number != int(number) and Decimal(str(float(number))) != number:
        raise ValueError("Price cannot be represented by the game client")
    return number


def money(value):
    text = format(price(value), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def normalize(items, kind):
    if not isinstance(items, list):
        raise MonitorError("Market list schema changed.")
    result, seen = [], set()
    for item in items:
        fields = [
            field
            for field in TYPES[kind]
            if isinstance(item, dict) and isinstance(item.get(field), dict)
        ]
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or not item["id"]
            or item["id"] in seen
            or len(fields) != 1
        ):
            raise MonitorError("Market item schema changed.")
        field = fields[0]
        group = item[field].get(
            "region"
            if kind == "condo"
            else "tier"
            if field in ("dungeonSeasonChest", "pyramidChest")
            else "rarity"
        )
        if not isinstance(group, str) or not group:
            raise MonitorError("Market group schema changed.")
        try:
            amount = money(item.get("price"))
        except ValueError:
            raise MonitorError("Market price schema changed.") from None
        seen.add(item["id"])
        result.append(
            {
                "id": item["id"],
                "price": amount,
                "seller": item.get("username")
                if isinstance(item.get("username"), str)
                else None,
                "group": field + ":" + group if kind == "box" else group,
                **({"level": condo_level(item[field])} if kind == "condo" else {}),
            }
        )
    return result


async def refresh(state, game, kind):
    items = []
    for api_type in TYPES[kind]:
        rows = await get(game, "/market?type=" + api_type)
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or api_type not in row for row in rows
        ):
            raise MonitorError("Invalid market listing")
        items.extend(rows)
    state.set("market_" + kind, dict(at=time.time(), items=normalize(items, kind)))
