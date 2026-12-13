"""Map geometry and eligibility for siege travel estimates."""

import math
from decimal import Decimal

from .common import MonitorError


def number(value, minimum=0):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < minimum
    ):
        raise MonitorError("Изменился формат числовых данных игры.")
    return value


def accessible_cell(row):
    """Special-mode entrances are map cells but never ordinary loot destinations."""
    name = row.get("name")
    return (
        isinstance(name, str)
        and bool(name)
        and name not in {"pyramid", "infected-island"}
        and not name.startswith(("fort-", "pyramid-"))
        and not row.get("comingSoon")
        and not row.get("disabled")
    )


def entry_cost(region):
    payments = [r for r in region.get("require", []) if r.get("type") == "payment"]
    if not payments:
        return Decimal(0)
    if len(payments) != 1:
        return None
    value = payments[0].get("huntAmount")
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        return None  # Never fall back to Stars/tickets or an unknown price.
    return Decimal(str(value))


def owned(item):
    return not item.get("isOnMarket") and not item.get("market")


def adjacent(source, target):
    # Exact parity rule from the official client, including its training-camp fix.
    sr, sc = (
        (0, 3)
        if source["name"] == "training-camp"
        else (source["rowIndex"], source["columnIndex"])
    )
    tr, tc = (
        (0, 3)
        if target["name"] == "training-camp"
        else (target["rowIndex"], target["columnIndex"])
    )
    low = sc if tr % 2 != 0 and tr != sr else sc - 1
    high = sc if tr % 2 == 0 and tr != sr else sc + 1
    return max(sr - 1, 0) <= tr <= sr + 1 and low <= tc <= high


def edge(source, target, condos):
    if source["name"] == target["name"]:
        return "stay"
    if source["name"] in condos and target["name"] in condos:
        return "condo"
    if source["name"] == "pyramid" and not target["name"].startswith("fishing"):
        return "pyramid-exit"
    return "walk" if adjacent(source, target) else None


def compatible(region, weapon, *, final=False):
    if not accessible_cell(region) or not owned(weapon):
        return False
    fishing = region["name"].startswith("fishing-spot-")
    if fishing != (weapon.get("name") == "fishing_rod") or (fishing and not final):
        return False
    if weapon.get("name") == "silver-katana":
        return False
    requirements = region.get("require", [])
    if not isinstance(requirements, list):
        raise MonitorError("Изменился формат условий перехода.")
    for requirement in requirements:
        kind = requirement.get("type")
        if kind == "weapon":
            if weapon["name"] != requirement.get("name") or weapon.get(
                "level", 0
            ) < number(requirement.get("level", 0)):
                return False
        elif kind == "item" and fishing and final:
            if requirement.get("itemName") != "fish-hook":
                return False
        elif kind == "payment" and entry_cost(region) is not None:
            continue
        else:
            # Consumed land items and newly introduced requirements remain blocked.
            return False
    return True
