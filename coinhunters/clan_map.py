"""Live location data, grouped by clan. Only display fields leave the server."""

import asyncio
import json
import math
import time
from collections import defaultdict
from pathlib import Path

from . import condo, contributions, shelters
from .common import MonitorError
from .render import NAMES

DATA = json.loads(Path(__file__).with_name("map_data.json").read_text("utf-8"))
POINTS = {r["id"]: r for r in DATA["points"]}
LABELS = {
    **NAMES,
    "training-camp": "Учебный лагерь",
    "pyramid": "Пирамиды",
    "infected-island": "Заражённый остров",
    "fort-yellow": "Жёлтый форт",
    "fort-green": "Зелёный форт",
    "fort-blue": "Синий форт",
    "fort-violet": "Фиолетовый форт",
    **{f"fishing-spot-{i}": f"Рыбалка №{i}" for i in range(1, 5)},
}


def positions(roster, now):
    people = defaultdict(list)
    for index, member in enumerate(roster["members"], 1):
        user = member["user"]
        region = user.get("currentRegion")
        people[region if region in POINTS else ""].append(
            user.get("name") or f"Охотник №{index}"
        )
    return dict(
        clan=roster.get("name") or roster["tag"],
        at=now,
        points=[
            dict(
                **p, label=LABELS.get(k, k), people=sorted(people[k], key=str.casefold)
            )
            for k, p in POINTS.items()
        ],
        unplaced=people[""],
    )


def drops(detail, key, local_images):
    if detail.get("name") != key or not isinstance(detail.get("drop"), list):
        raise MonitorError("Invalid region data")
    result = []
    for item in detail["drop"]:
        icon, rarity, chance = item["iconName"], item["type"], item["chance"]
        if (
            type(chance) not in (int, float)
            or not math.isfinite(chance)
            or not 0 <= chance <= 100
        ):
            raise MonitorError("Invalid chance")
        if rarity == "legendary" and not icon.startswith(("ai-chip-", "jewel-box-")):
            icon = icon.removesuffix("-legendary")
        catalog = DATA["items"]
        meta = catalog.get(f"{icon}:{rarity}") or next(
            (v for k, v in catalog.items() if k.startswith(icon + ":")), None
        )
        image = None
        if meta:
            image = "/map-item/" + meta[2] if local_images else meta[1]
        result.append(
            dict(
                name=meta[0] if meta else item.get("name") or icon,
                rarity=rarity,
                chance=chance,
                image=image,
            )
        )
    return sorted(result, key=lambda i: -i["chance"])


POSITION_INTERVAL = 60


def latest_positions(state, clan):
    """Use the collector's last successful observation, even for an unchanged roster."""
    row = state.db.execute(
        """
        SELECT s.payload, h.last FROM contribution_snapshots s
        JOIN contribution_health h ON h.clan=s.clan AND h.source='roster'
        WHERE s.clan=? AND s.kind='roster' ORDER BY s.at DESC LIMIT 1
    """,
        (clan,),
    ).fetchone()
    if not row or not row[1] or not 0 <= time.time() - row[1] < 300:
        return None
    roster = json.loads(row[0])
    if roster.get("id") != clan:
        return None
    return positions(roster, int(row[1]))


class ClanMap:
    def __init__(self, local_images=False, seed=None, state=None):
        self.state = state
        self.seed = seed
        self.jobs = {}
        self.local_images = local_images
        self.cache = {}
        self.locks = defaultdict(asyncio.Lock)
        self.inventory = {}

    async def close(self, app=None):
        for task in self.jobs.values():
            task.cancel()
        await asyncio.gather(*self.jobs.values(), return_exceptions=True)

    @staticmethod
    def homes(inv):
        summary = condo.summarize(inv)
        return dict(
            at=int(inv["attempted_at"]),
            total=summary["total"],
            homes={row["region"]: row["owners"] for row in summary["rows"]},
        )

    async def fetch_homes(self, clan, client, batch, key, previous):
        try:
            old = self.inventory.get(clan, {})
            for attempt in range(2):
                retry = bool(
                    old
                    and not old.get("complete")
                    and time.time() - old["attempted_at"] < 600
                )
                inv = await shelters.collect_shelters(
                    client, batch, old, retry_failed=retry
                )
                self.inventory[clan] = old = inv
                if inv.get("complete") or inv.get("blocked_until", 0) > time.time():
                    break
            result = self.homes(inv)
            ttl = 300
        except Exception:
            result = dict(previous or {}, stale=True)
            ttl = 60
        self.cache[key] = (time.monotonic() + ttl, result)

    async def query(self, clan, resolve, body):
        layer = body.get("layer", "people")
        region = body.get("region", "")
        if (
            layer not in ("people", "homes", "loot")
            or not isinstance(region, str)
            or (layer == "loot" and region not in POINTS)
        ):
            raise ValueError("Unknown map selection")
        key = (clan, layer, region if layer == "loot" else "")
        async with self.locks[key]:
            expires, previous = self.cache.get(key, (0, None))
            if expires > time.monotonic():
                if previous is None:
                    raise MonitorError("Position refresh pending")
                return previous
            job = self.jobs.get(clan)
            if layer == "homes" and job and not job.done():
                return dict(previous or {}, pending=True)
            if layer == "people" and self.state is not None:
                snapshot = latest_positions(self.state, clan)
                if snapshot is not None:
                    self.cache[key] = (time.monotonic() + POSITION_INTERVAL, snapshot)
                    return snapshot
            if layer == "people":
                # Coalesce failed fallback requests as well as successful ones.
                self.cache[key] = (time.monotonic() + POSITION_INTERVAL, None)
            client, roster = await resolve()
            if not clan or roster.get("id") != clan:
                raise MonitorError("Clan mismatch")
            now = int(time.time())
            if layer == "people":
                result = positions(roster, now)
                ttl = POSITION_INTERVAL
            elif layer == "homes":
                members = shelters.member_records(roster)
                batch = dict(id=clan, tag=roster["tag"], members=members, at=now)
                saved = self.seed(clan) if self.seed else None
                if (
                    saved
                    and saved.get("complete")
                    and saved.get("clan_id") == clan
                    and set(saved.get("members", {})) == {m["user_id"] for m in members}
                    and saved.get("attempted_at", 0) > (previous or {}).get("at", 0)
                    and now - saved.get("attempted_at", 0) < 86400
                ):
                    previous = self.homes(saved)
                    self.cache[key] = (0, previous)
                    if now - previous["at"] < 300:
                        self.cache[key] = (
                            time.monotonic() + 300 - max(0, now - previous["at"]),
                            previous,
                        )
                        return previous
                task = asyncio.create_task(
                    self.fetch_homes(clan, client, batch, key, previous)
                )
                self.jobs[clan] = task
                await asyncio.wait([task], timeout=0.25)
                if task.done():
                    return self.cache[key][1]
                return dict(previous or {}, pending=True)
            else:
                if region.startswith("fort-"):
                    result = dict(region=region, items=[], special=True)
                else:
                    detail = await contributions.get(client, "/map/" + region)
                    result = dict(
                        region=region, items=drops(detail, region, self.local_images)
                    )
                ttl = 600
            self.cache[key] = (time.monotonic() + ttl, result)
            return result
