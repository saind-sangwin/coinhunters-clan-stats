"""Clan-scoped command history, readiness and opt-in Telegram digests."""

import time
from datetime import datetime, timezone

from . import siege_forecast
from .render import NAMES


def key(land):
    return land["region"] + "/" + str(land.get("siegeStartAt") or "free")


def track(state, lands, now):
    from .headquarters import active_orders, moment

    _, orders = active_orders(state, lands, now)
    old = state.get("hq_log", {})
    log = {
        k: dict(v, changes=v["changes"][:])
        for k, v in old.items()
        if v["end"] > now - 90 * 86400
    }
    for region, z in lands.items():
        end = moment(z.get("siegeEndsAt"))
        if (
            z.get("state") != "siege"
            or not end
            or end <= now
            or not z.get("siegeStartAt")
        ):
            continue
        entry = log.setdefault(key(z), dict(end=end, changes=[]))
        entry["end"] = end
        current = orders.get(region) or {}
        change = [
            current.get("priority", 0),
            current.get("text", ""),
            current.get("fighter", ""),
        ]
        changes = entry["changes"]
        if not changes or changes[-1][1:] != change:
            changes.append([int(now), *change])
    if log != old:
        state.set("hq_log", log)


def observe(state, snapshot, clan, now):
    from .headquarters import (
        active_orders,
        inventory_by_region,
        latest,
        remember_targets,
    )

    lands = {z["region"]: z for z in snapshot["lands"]}
    track(state, lands, now)
    roster = latest(state.db, clan, "roster")
    if not roster:
        return
    owners = inventory_by_region(roster, state.get("clan_shelters") or {}, now)
    _, orders = active_orders(state, lands, now)
    remember_targets(
        state, orders, lands, owners, snapshot.get("config", {}).get("attacks", []), now
    )


def ready(state, land, uid, values, now):
    from .headquarters import moment

    end = moment(land.get("siegeEndsAt"))
    if (
        not uid
        or land.get("state") != "siege"
        or not end
        or end <= now
        or not land.get("siegeStartAt")
    ):
        raise ValueError()
    if not values or any(
        k not in ("attending", "bomb", "dynamite") or type(v) != bool
        for k, v in values.items()
    ):
        raise ValueError()
    events = {k: v for k, v in state.get("hq_ready", {}).items() if v["end"] > now}
    row = events.setdefault(key(land), dict(end=end, answers={}))["answers"].setdefault(
        uid, {}
    )
    row.update(values, at=int(now))
    for k in values:
        row[k + "At"] = int(now)
    state.set("hq_ready", events)


def chat_answer(state, target, user, field, value):
    land = target.get("land", {})
    uid = state.get("hq_links", {}).get(str(user))
    if (
        uid
        and land.get("state") == "siege"
        and uid in target.get("shelter_members", {})
    ):
        try:
            ready(state, land, uid, {field: value}, time.time())
        except ValueError:
            pass


def update_target(state, land, user, uid, values):
    targets = state.get("attack_targets", {})
    for row in targets.values():
        if row.get("closed") or key(row["land"]) != key(land):
            continue
        if "attending" in values:
            row.setdefault("attendance", {})[str(user)] = dict(
                member_id=uid, attending=values["attending"]
            )
        for item in ("bomb", "dynamite"):
            if values.get(item) is False:
                row.get("contributions", {}).get(str(user), {}).pop(item, None)
        row["dirty"] = True
    state.set("attack_targets", targets)


def limits(board, land, clan, now):
    from .headquarters import moment

    end = moment(land.get("siegeEndsAt"))
    if land["state"] != "siege" or not end or end <= now:
        return []
    at = datetime.fromtimestamp(end, timezone.utc)
    teams = {s["clan"]["id"]: s["clan"]["tag"] for s in land.get("standings") or []}
    teams[clan] = "Мы"
    results = []
    for cid, tag in teams.items():
        can = siege_forecast.eligible(
            cid,
            land.get("baseYieldRep"),
            board,
            as_of=datetime.fromtimestamp(now, timezone.utc),
            deadline=at,
        )
        scenario = (
            siege_forecast.project_capture(board, cid, land["region"], at)
            if can
            else None
        )
        if can is False or scenario and scenario["released"]:
            results.append(
                dict(
                    tag=tag,
                    blocked=can is False,
                    release=scenario and scenario["released"],
                )
            )
    return results


def digest(state, snapshot, now):
    from .headquarters import moment

    prev = state.get("hq_reminders", {})
    status = {}
    alerts = []
    freed = []
    for z in snapshot.get("lands", []):
        r = z["region"]
        end = moment(z.get("siegeEndsAt")) or 0
        left = end - now
        mark = (
            next((m for m in (10, 30, 90) if 0 < left <= m * 60), 0)
            if z["state"] == "siege"
            else 0
        )
        old = prev.get(r, {})
        status[r] = dict(status=z["state"], event=key(z), stage=mark)
        if z["state"] == "free" and old.get("status") == "owned":
            freed.append(NAMES.get(r, r))
        if mark and (key(z) != old.get("event") or mark != old.get("stage")):
            alerts.append((left, r))
    if status != prev:
        state.set("hq_reminders", status)
    msgs = []
    if alerts:
        msgs.append(
            "⏳ Завершаются осады\n"
            + "\n".join(
                f"{NAMES.get(r, r)} · {max(1, int((left + 59) // 60))} мин"
                for left, r in sorted(alerts)
            )
        )
    if freed:
        msgs.append("🟢 Освободились земли\n" + " · ".join(freed))
    return msgs


async def notify(state, client, snapshot, now):
    if not state.get("hq_settings", {}).get("reminders"):
        return
    for text in digest(state, snapshot, now):
        payload = dict(chat_id=client.chat_id, text=text)
        await client.call("sendMessage", payload)


async def refresh_order_inventory(scoped, client, roster, now):
    # Only for a live order, once per inventory interval. One collector per clan.
    from . import shelters

    orders = scoped.get("hq_orders_v1", {}).get("orders", {})
    if not any(row["expires"] > now and row["priority"] > 0 for row in orders.values()):
        return
    old = scoped.get("clan_shelters") or {}
    if now < max(old.get("blocked_until", 0), old.get("attempted_at", 0) + 480):
        return
    batch = dict(
        id=roster["id"],
        tag=roster["tag"],
        members=shelters.member_records(roster),
        at=now,
    )
    result = await shelters.collect_shelters(client, batch, old)
    if scoped.get("clan_shelters", {}).get("attempted_at", 0) < result["attempted_at"]:
        scoped.set("clan_shelters", result)
