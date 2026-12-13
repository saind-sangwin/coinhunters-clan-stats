"""Clan dashboard projections. Never send game objects or player IDs to the browser."""

import asyncio
import json
import math
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
from aiohttp import web

from . import clan_map, contributions, siege_forecast, targets
from .common import MonitorError
from .render import parse_time
from .shelters import condo_level


def moment(value):
    try:
        return int(parse_time(value).timestamp())
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def latest(db, clan, kind, default=None):
    row = db.execute(
        "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind=? ORDER BY at DESC LIMIT 1",
        (clan, kind),
    ).fetchone()
    return json.loads(row[0]) if row else default


def strike_range(hits, damage, attacks):
    """All feasible counts using the game's current three per-hit amounts."""
    if (
        type(hits) is not int
        or type(damage) is not int
        or not 0 <= hits <= 10000
        or damage < 0
    ):
        return None
    if hits == 0:
        return (0, 0) if damage == 0 else None
    if len(attacks) != 3 or any(
        type(a.get("damage")) is not int or a["damage"] <= 0 for a in attacks
    ):
        return None
    condo = [a["damage"] for a in attacks if a.get("type") == "condo"]
    items = sorted(a["damage"] for a in attacks if a.get("type") == "item")
    if len(condo) != 1 or len(items) != 2 or items[1] == items[0]:
        return None
    low, high = items
    feasible = []
    for number in range(hits + 1):
        extra = damage - number * condo[0] - (hits - number) * low
        if 0 <= extra <= (hits - number) * (high - low) and not extra % (high - low):
            feasible.append(number)
    return (min(feasible), max(feasible)) if feasible else None


def attack_rows(clan, land, report, attacks, owners, *, final=False):
    """Only infer absences for the exact active window and a reconciled scoreboard."""
    if (
        not report
        or bool(report.get("to")) != final
        or report.get("region") != land["region"]
        or not report.get("from")
        or report["from"] != land.get("siegeStartAt")
        or report.get("totalDamage") != land.get("totalDamage")
    ):
        return None
    rows = report.get("attackers") or []
    if (
        report.get("attackerCount") != len(rows)
        or len({r.get("userId") for r in rows}) != len(rows)
        or sum(r["damage"] for r in rows) != report["totalDamage"]
    ):
        return None
    ours = {r["userId"]: r for r in rows if (r.get("clan") or {}).get("id") == clan}
    public = [
        dict(name=p.get("name") or "Участник", damage=p["damage"], hits=p["hits"])
        for p in ours.values()
    ]
    result = dict(players=public, homes=None)
    if owners is None:
        return result
    estimates = []
    for uid, (name, cap) in owners.items():
        p = ours.get(uid, {})
        bounds = strike_range(p.get("hits", 0), p.get("damage", 0), attacks)
        if bounds and bounds[0] == bounds[1] and bounds[0] <= cap:
            count = bounds[0]
        else:
            count = None
        estimates.append(dict(name=name, capacity=cap, used=count))
    result["homes"] = estimates
    return result


def inventory_by_region(roster, inv, now):
    members = inv.get("members", {})
    if (
        not inv.get("complete")
        or inv.get("clan_id") != roster["id"]
        or not 0 <= now - inv.get("attempted_at", 0) < 600
        or set(members) != {m["userId"] for m in roster["members"]}
    ):
        return None
    grouped = defaultdict(dict)
    seen = set()
    for uid, member in members.items():
        if member.get("status") != "ok":
            return None
        counts = Counter()
        for asset in member["shelters"]:
            if asset["id"] in seen:
                return None
            seen.add(asset["id"])
            if not asset.get("isOnMarket"):
                counts[asset["region"]] += condo_level(asset)
        for region, cap in counts.items():
            grouped[region][uid] = (member.get("name") or "Участник", cap)
    return grouped


def member(roster, user):
    username = (user.get("username") or "").lstrip("@").casefold()
    matches = [
        m
        for m in roster["members"]
        if username and (m["user"].get("name") or "").lstrip("@").casefold() == username
    ]
    return matches[0] if len(matches) == 1 else None


def officer(roster, user):
    m = member(roster, user)
    return bool(m and roster.get("leaderId") and m["userId"] == roster["leaderId"])


def save_order(state, roster, body, lands, now):
    # Orders are local notes only. No chat sends or game requests.
    key = "hq_orders_v1"
    data = state.get(key, {})
    region = body.get("region")
    if region == "skill":
        value = body.get("skill")
        if not isinstance(value, str) or (
            value and value not in (roster.get("skills") or {})
        ):
            raise ValueError()
        data["skill"] = value
    else:
        if not isinstance(region, str) or region not in lands:
            raise ValueError()
        orders = data.setdefault("orders", {})
        priority, text, who = (
            body.get("priority"),
            body.get("text", ""),
            body.get("fighter", ""),
        )
        if (
            type(priority) is not int
            or priority not in range(4)
            or not isinstance(text, str)
            or len(text) > 180
            or not isinstance(who, str)
            or (who and who not in [m["user"].get("name") for m in roster["members"]])
        ):
            raise ValueError()
        if not priority:
            orders.pop(region, None)
        else:
            land = lands[region]
            end = moment(land.get("siegeEndsAt")) if land["state"] == "siege" else None
            orders[region] = dict(
                priority=priority,
                text=text.strip(),
                fighter=who,
                expires=end or now + 86400,
                start=land.get("siegeStartAt"),
            )
    state.set(key, data)


def active_orders(scoped, lands, now):
    data = scoped.get("hq_orders_v1", {})
    orders = {}
    for key, row in data.get("orders", {}).items():
        if (
            key in lands
            and row["expires"] > now
            and (not row.get("start") or lands[key].get("siegeStartAt") == row["start"])
        ):
            orders[key] = {
                k: row[k] for k in ("priority", "text", "fighter", "expires")
            }
    for row in scoped.get("attack_targets", {}).values():
        key = row.get("region")
        if key not in lands or row.get("closed") or lands[key]["state"] == "owned":
            continue
        if row.get("siege_start") and row["siege_start"] != lands[key].get(
            "siegeStartAt"
        ):
            continue
        order = orders.setdefault(
            key, dict(priority=1, text="Цель из чата клана", fighter="")
        )
        order["chat"] = True
        order["planned"] = sum(targets.planned_damage(row))
    return data.get("skill"), orders


def remember_targets(scoped, orders, lands, owners, attacks, now):
    """Keep the observed capacity, not a reconstruction from future owners."""
    if owners is None or not orders:
        return
    key = "hq_observed_orders_v1"
    saved = scoped.get(key, {})
    current = {k: v for k, v in saved.items() if v["end"] > now - 30 * 86400}
    for region, order in orders.items():
        z = lands[region]
        end = moment(z.get("siegeEndsAt"))
        if z["state"] != "siege" or not end or end <= now or not z.get("siegeStartAt"):
            continue
        event = region + "/" + z["siegeStartAt"]
        if event not in current:
            current[event] = dict(
                region=region,
                start=z["siegeStartAt"],
                end=end,
                capacity=owners.get(region, {}),
                attacks=attacks,
                observed=now,
                priority=order["priority"],
            )
    if current != saved:
        scoped.set(key, current)


def finished_targets(scoped, clan, now):
    result = []
    for event in sorted(
        scoped.get("hq_observed_orders_v1", {}).values(), key=lambda e: -e["end"]
    ):
        if not now - 30 * 86400 <= event["end"] <= now:
            continue
        region, end = event["region"], event["end"]
        row = scoped.db.execute(
            """SELECT payload FROM contribution_snapshots
           WHERE clan=? AND kind=? AND at>=? AND at<=?
             AND json_extract(payload,'$.from')=? AND json_extract(payload,'$.to') IS NOT NULL
           ORDER BY at DESC LIMIT 1""",
            (clan, "siege:" + region, end - 1, end + 86400, event["start"]),
        ).fetchone()
        stats = None
        if row:
            report = json.loads(row[0])
            if abs((moment(report.get("to")) or 0) - end) <= 1:
                stats = attack_rows(
                    clan,
                    dict(
                        region=region,
                        siegeStartAt=event["start"],
                        totalDamage=report["totalDamage"],
                    ),
                    report,
                    event["attacks"],
                    event["capacity"],
                    final=True,
                )
        result.append(
            dict(
                region=region,
                end=end,
                observed=event["observed"],
                priority=event["priority"],
                homes=stats["homes"] if stats else None,
            )
        )
        if len(result) == 60:
            break
    return result


def project_roster(r):
    people = []
    for m in r["members"]:
        u = m["user"]
        people.append(
            dict(
                name=u.get("name") or "Участник",
                role=m.get("rank"),
                recruit=bool(m.get("isRecruit")),
                region=u.get("currentRegion"),
                weapon=u.get("weapon"),
                level=u.get("weaponLevel"),
                power=u.get("power"),
                weekly=m.get("weeklyPoints"),
                lifetime=m.get("lifetimePoints"),
            )
        )
    info = {
        k: r.get(k)
        for k in (
            "name",
            "tag",
            "level",
            "xp",
            "xpNext",
            "landCap",
            "membersCount",
            "seats",
            "reputation",
            "treasuryCoins",
            "storageHunt",
        )
    }
    info["skills"] = {
        k: v for k, v in (r.get("skills") or {}).items() if type(v) is int
    }
    return people, info


def history_rows(db, clan, lands):
    rows = []
    for key in lands:
        for entry in latest(db, clan, "siege_history:" + key, []):
            at = moment(entry.get("wonAt"))
            if not at:
                continue
            rows.append(
                dict(
                    region=key,
                    at=at,
                    tag=entry.get("tag"),
                    mine=entry.get("clanId") == clan,
                    damage=entry.get("damage"),
                    hunt=entry.get("huntPaid"),
                    rep=entry.get("repPaid"),
                )
            )
    return sorted(rows, key=lambda x: -x["at"])


def estimate(land, history, clan, board, now):
    current = datetime.fromtimestamp(now, timezone.utc)
    opening, deadline = siege_forecast.siege_window(land, board, current)
    tier = land.get("baseYieldRep")
    live = {s["clan"]["id"] for s in land.get("standings") or []}

    def available(cid):
        return (
            cid in live
            or siege_forecast.eligible(
                cid, tier, board, opening=opening, deadline=deadline, as_of=current
            )
            is not False
        )

    # A transparent historical benchmark, not a promise of victory.
    rivals = [
        (
            siege_forecast.clan_baseline(row, land["region"], land.get("baseYieldRep")),
            row["tag"],
        )
        for cid, row in history.items()
        if cid != clan and row["all"] and available(cid)
    ]
    rivals.extend(
        (s["damage"], s["clan"]["tag"])
        for s in land.get("standings") or []
        if s["clan"]["id"] != clan
    )
    if not rivals:
        return None
    value, tag = max(rivals)
    return dict(target=(math.ceil(value / 10**9) + 1) * 10**9, tag=tag)


class Headquarters:
    def __init__(self, state, game, world):
        self.state, self.game, self.world = state, game, world
        self.cache, self.locks = {}, defaultdict(asyncio.Lock)
        self.slots = asyncio.Semaphore(2)

    async def cached(self, key, ttl, fn):
        async with self.locks[key]:
            until, data = self.cache.get(key, (0, None))
            if until <= time.monotonic():
                try:
                    data = await fn()
                except (
                    TimeoutError,
                    MonitorError,
                    httpx.HTTPError,
                    KeyError,
                    ValueError,
                    TypeError,
                ):
                    data = None
                self.cache[key] = (time.monotonic() + ttl, data)
            return data

    async def get(self, path):
        async with self.slots:
            return await asyncio.wait_for(contributions.get(self.game, path), timeout=8)

    async def ranking(self):
        rows = []
        for _ in range(10):
            page = await self.get(
                "/clans?start=%d&limit=50&sort=reputation" % len(rows)
            )
            rows.extend(
                {
                    k: r.get(k)
                    for k in (
                        "id",
                        "tag",
                        "name",
                        "level",
                        "membersCount",
                        "seats",
                        "reputation",
                        "totalPower",
                    )
                }
                for r in page["items"]
            )
            if not page.get("hasMore") or not page["items"]:
                break
        return rows

    async def opponents(self, clan, lands):
        clans = {}
        for land in lands.values():
            for c in [land.get("owner")] + [
                s["clan"] for s in land.get("standings") or []
            ]:
                if c and c["id"] != clan:
                    clans[c["id"]] = c["tag"]

        async def one(cid):
            async def fetch():
                cached = clan_map.latest_positions(self.state, cid)
                if cached and time.time() - cached["at"] < 60:
                    return dict(
                        tag=clans[cid],
                        at=cached["at"],
                        people=[
                            [p["id"], name]
                            for p in cached["points"]
                            for name in p["people"]
                        ],
                    )
                r = await self.get("/clan/" + quote(cid, safe=""))
                if r["id"] != cid:
                    raise ValueError()
                return dict(
                    tag=r["tag"],
                    at=int(time.time()),
                    people=[
                        [
                            m["user"]["currentRegion"],
                            m["user"].get("name") or "Участник",
                        ]
                        for m in r["members"]
                        if m["user"].get("currentRegion") in clan_map.POINTS
                    ],
                )

            return await self.cached(("opponent", cid), 60, fetch)

        batch = await asyncio.gather(*(one(cid) for cid in clans))
        return dict(
            groups=[g for g in batch if g],
            missing=[clans[c] for c, g in zip(clans, batch) if not g],
        )

    async def query(self, clan, user, body, resolve):
        state = scoped = self.state
        now = time.time()
        snapshot = state.get("latest", {})
        observed = moment(snapshot.get("at"))
        board = snapshot.get("snapshot", {})
        lands = {
            x["region"]: x
            for x in board.get("lands", [])
            if x["region"] in clan_map.POINTS
        }
        part = body.get("part", "overview")
        if part == "opponents":
            return await self.opponents(clan, lands)
        if part == "ranking":
            ranking = await self.cached("ranking", 300, self.ranking)
            if ranking is None:
                raise MonitorError("Ranking unavailable")
            held = Counter(l["owner"]["id"] for l in lands.values() if l.get("owner"))
            return dict(
                rows=[
                    dict(
                        **{k: v for k, v in row.items() if k != "id"},
                        rank=i + 1,
                        mine=row["id"] == clan,
                        lands=held[row["id"]],
                        cap=row["level"] + 1,
                    )
                    for i, row in enumerate(ranking)
                ]
            )
        if part == "history":
            return dict(rows=history_rows(state.db, clan, clan_map.POINTS))
        if part not in ("overview", "order", "shelters", "finished", "plans"):
            raise ValueError()
        roster = latest(state.db, clan, "roster")
        if not roster or roster.get("id") != clan:
            raise MonitorError("Roster unavailable")
        health = {
            s: t
            for s, t in state.db.execute(
                "SELECT source,last FROM contribution_health WHERE clan=?", (clan,)
            )
        }
        fresh = 0 <= now - (health.get("roster") or 0) < 300
        viewer = member(roster, user) if fresh else None
        can_edit = fresh and officer(roster, user)
        if part == "finished":
            if not can_edit:
                raise web.HTTPForbidden()
            return dict(rows=finished_targets(scoped, clan, now))
        if part in ("plans", "order"):
            if not can_edit or (
                part == "order" and (not observed or not 0 <= now - observed < 300)
            ):
                raise web.HTTPForbidden()
            _, current = await resolve()
            if current.get("id") != clan or not officer(current, user):
                raise web.HTTPForbidden()
            if part == "plans":
                from .hunt_payouts import plan_history

                return plan_history(scoped, clan, now)
            save_order(scoped, current, body, lands, now)
        pending = False
        if part == "shelters":
            status = await self.world.query(clan, resolve, dict(layer="homes"))
            pending = bool(status.get("pending"))
        inv = self.world.inventory.get(clan) or scoped.get("clan_shelters") or {}
        owners = inventory_by_region(roster, inv, now) if fresh else None
        skill, orders = active_orders(scoped, lands, now)
        people, info = project_roster(roster)
        try:
            if observed:
                if getattr(self, "_forecast_at", None) != observed:
                    self._history = siege_forecast.history(state, snapshot["at"])
                    self._forecast_at = observed
                history = self._history
            else:
                history = {}
        except sqlite3.OperationalError:
            history = {}
        attacks = board.get("config", {}).get("attacks", [])
        if observed and 0 <= now - observed < 300:
            remember_targets(scoped, orders, lands, owners, attacks, now)
        rows = []
        for region, land in lands.items():
            owner = land.get("owner") or {}
            scores = [
                dict(
                    tag=s["clan"]["tag"],
                    damage=s["damage"],
                    mine=s["clan"]["id"] == clan,
                    leader=s.get("rank") == 1 and s.get("ranked", True),
                )
                for s in land.get("standings") or []
            ]
            row = dict(
                region=region,
                status=land["state"],
                tag=owner.get("tag"),
                mine=owner.get("id") == clan,
                end=moment(
                    land.get("siegeEndsAt")
                    if land["state"] == "siege"
                    else land.get("controlUntil")
                ),
                rep=land.get("baseYieldRep"),
                scores=scores,
                order=orders.get(region),
                forecast=estimate(land, history, clan, board, now)
                if observed and 0 <= now - observed < 300
                else None,
            )
            if (
                land["state"] == "siege"
                and observed
                and 0 <= now - observed < 300
                and row["end"]
                and row["end"] > now
            ):
                report = latest(state.db, clan, "siege:" + region)
                row["strikes"] = attack_rows(
                    clan,
                    land,
                    report,
                    attacks,
                    owners[region] if owners is not None else None,
                )
            rows.append(row)
        mission = (latest(state.db, clan, "mission") or {}).get("mission") or {}
        return dict(
            clan=info,
            people=people,
            viewerName=viewer["user"]["name"] if viewer else None,
            apartments=self.world.homes(inv)["homes"] if owners is not None else None,
            lands=rows,
            now=now,
            at=observed,
            rosterAt=health.get("roster"),
            points=[
                dict(**p, label=clan_map.LABELS.get(k, k), people=[])
                for k, p in clan_map.POINTS.items()
            ],
            mission={
                k: mission.get(k)
                for k in (
                    "key",
                    "progressPoints",
                    "requiredPoints",
                    "rewardHunt",
                    "status",
                    "expiresAt",
                )
            },
            siegeAt=health.get("sieges"),
            homesAt=inv.get("attempted_at") if owners is not None else None,
            pending=pending,
            skill=skill,
            canEdit=can_edit,
        )
