"""Observed siege results and estimates for the map."""

import math
from copy import deepcopy
from datetime import timedelta
from .render import parse_time

HISTORY_DAYS = 60
FINAL_WINDOW = timedelta(minutes=15)


def own(standing, cfg):
    clan = standing["clan"]
    return clan["id"] == cfg["own_clan_id"]


def scores(land, cfg):
    own_damage = max((s["damage"] for s in land["standings"] if own(s, cfg)), default=0)
    enemy_damage = max(
        (s["damage"] for s in land["standings"] if not own(s, cfg)), default=0
    )
    return own_damage, enemy_damage


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS siege_cases (
        region TEXT NOT NULL, siege_start TEXT NOT NULL, ends_at TEXT NOT NULL,
        first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, yield_rep REAL,
        own_peak INTEGER NOT NULL, enemy_peak INTEGER NOT NULL,
        status TEXT NOT NULL, complete INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (region, siege_start))""")
    db.execute(
        "CREATE INDEX IF NOT EXISTS siege_cases_complete ON siege_cases(complete, last_seen)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS siege_clan_cases (
        region TEXT NOT NULL, siege_start TEXT NOT NULL, clan_id TEXT NOT NULL,
        clan_tag TEXT NOT NULL, peak INTEGER NOT NULL,
        PRIMARY KEY (region, siege_start, clan_id))""")


def _observe(db, at, snapshot, cfg):
    current = set()
    for land in snapshot["lands"]:
        if land["state"] != "siege":
            continue
        key = (land["region"], land["siegeStartAt"])
        current.add(key)
        ours, enemy = scores(land, cfg)
        db.execute(
            """INSERT INTO siege_cases
            (region,siege_start,ends_at,first_seen,last_seen,yield_rep,own_peak,enemy_peak,status)
            VALUES (?,?,?,?,?,?,?,?, 'active')
            ON CONFLICT(region,siege_start) DO UPDATE SET
            ends_at=excluded.ends_at, last_seen=excluded.last_seen,
            yield_rep=excluded.yield_rep,
            own_peak=MAX(siege_cases.own_peak,excluded.own_peak),
            enemy_peak=MAX(siege_cases.enemy_peak,excluded.enemy_peak),
            status='active', complete=0""",
            (
                land["region"],
                land["siegeStartAt"],
                land["siegeEndsAt"],
                at,
                at,
                land.get("baseYieldRep"),
                ours,
                enemy,
            ),
        )
        for standing in land["standings"]:
            clan = standing["clan"]
            db.execute(
                """INSERT INTO siege_clan_cases
                (region,siege_start,clan_id,clan_tag,peak) VALUES (?,?,?,?,?)
                ON CONFLICT(region,siege_start,clan_id) DO UPDATE SET
                clan_tag=excluded.clan_tag,
                peak=MAX(siege_clan_cases.peak,excluded.peak)""",
                (
                    land["region"],
                    land["siegeStartAt"],
                    clan["id"],
                    clan["tag"],
                    standing["damage"],
                ),
            )
    for region, start, end, last in db.execute(
        "SELECT region,siege_start,ends_at,last_seen FROM siege_cases WHERE status='active'"
    ).fetchall():
        if (region, start) in current:
            continue
        deadline, last_seen, closed = parse_time(end), parse_time(last), parse_time(at)
        complete = int(
            deadline - FINAL_WINDOW <= last_seen <= deadline + FINAL_WINDOW
            and closed >= deadline - timedelta(minutes=5)
        )
        db.execute(
            "UPDATE siege_cases SET status='closed',complete=? WHERE region=? AND siege_start=?",
            (complete, region, start),
        )


def observe(state, at, snapshot, cfg):
    schema(state.db)
    with state.db:
        _observe(state.db, at, snapshot, cfg)


def quantile(values, part):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(part * len(ordered)) - 1)] if ordered else None


def history(state, at):
    cutoff = (parse_time(at) - timedelta(days=HISTORY_DAYS)).isoformat()
    rows = state.db.execute(
        """SELECT c.region,c.yield_rep,r.clan_id,r.clan_tag,r.peak
        FROM siege_cases AS c JOIN siege_clan_cases AS r
        ON c.region=r.region AND c.siege_start=r.siege_start
        WHERE c.complete=1 AND c.last_seen>=?""",
        (cutoff,),
    ).fetchall()
    by_clan = {}
    for region, tier, clan_id, tag, damage in rows:
        clan = by_clan.setdefault(
            clan_id, {"tag": tag, "all": [], "by_tier": {}, "by_region": {}}
        )
        clan["tag"] = tag
        clan["all"].append(damage)
        clan["by_tier"].setdefault(tier, []).append(damage)
        clan["by_region"].setdefault(region, []).append(damage)
    return by_clan


def siege_window(land, snapshot, now):
    """Future windows assume the first attack immediately after release."""
    if land["state"] == "siege":
        return parse_time(land["siegeStartAt"]), parse_time(land["siegeEndsAt"])
    if land["state"] == "owned":
        try:
            start = max(now, parse_time(land["controlUntil"]))
        except (AttributeError, KeyError, TypeError, ValueError):
            return None, None
    else:
        start = now
    game_config = snapshot.get("config")
    duration = (
        game_config.get("siegeDurationMs") if isinstance(game_config, dict) else None
    )
    if (
        type(duration) not in (int, float)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        return start, None
    try:
        return start, start + timedelta(milliseconds=duration)
    except OverflowError:
        return start, None


def project_capture(snapshot, clan_id, region, at):
    """One conditional victory, including automatic eviction. Never mutates input."""
    limits = snapshot.get("land_limits")
    if (
        not isinstance(limits, dict)
        or limits.get("error")
        or not isinstance(limits.get("rows"), list)
    ):
        return None
    clan_row = next(
        (r for r in limits["rows"] if r.get("clan", {}).get("id") == clan_id), None
    )
    if clan_row is None or type(clan_row["clan"].get("level")) is not int:
        return None
    cap = clan_row["clan"]["level"] + 1
    config = snapshot.get("config")
    duration = config.get("controlDurationMs") if isinstance(config, dict) else None
    if (
        cap <= 0
        or type(duration) not in (int, float)
        or not math.isfinite(duration)
        or duration <= 0
    ):
        return None
    projected = deepcopy(snapshot)

    def free(land):
        land.update(
            state="free",
            owner=None,
            controlAt=None,
            controlUntil=None,
            siegeStartAt=None,
            siegeEndsAt=None,
            standings=[],
            totalDamage=0,
            leftTime=0,
        )

    try:
        target = next(land for land in projected["lands"] if land["region"] == region)
        if type(target.get("baseYieldRep")) is not int:
            return None
        if target["state"] == "siege" and parse_time(target["siegeEndsAt"]) != at:
            return None
        # Expiration precedes the hypothetical award; an expired holding cannot be evicted twice.
        for land in projected["lands"]:
            if land["state"] == "owned" and parse_time(land["controlUntil"]) <= at:
                free(land)
        if target["state"] == "owned":
            return None
        owned = [
            land
            for land in projected["lands"]
            if land["state"] == "owned" and land.get("owner", {}).get("id") == clan_id
        ]
        if len(owned) > cap:
            return None
        released = None
        if len(owned) == cap:
            if not all(type(land.get("baseYieldRep")) is int for land in owned):
                return None
            lowest = min(land["baseYieldRep"] for land in owned)
            if target["baseYieldRep"] <= lowest:
                return None
            candidates = [land for land in owned if land["baseYieldRep"] == lowest]
            if len(candidates) > 1:
                oldest = min(parse_time(land["controlAt"]) for land in candidates)
                candidates = [
                    land
                    for land in candidates
                    if parse_time(land["controlAt"]) == oldest
                ]
            if len(candidates) != 1:
                return None  # The game has not supplied a deterministic tie breaker.
            released = candidates[0]["region"]
            free(candidates[0])
        target.update(
            state="owned",
            owner=deepcopy(clan_row["clan"]),
            controlAt=at.isoformat(),
            controlUntil=(at + timedelta(milliseconds=duration)).isoformat(),
            siegeStartAt=None,
            siegeEndsAt=None,
            standings=[],
            totalDamage=0,
        )
        for row in projected["land_limits"]["rows"]:
            held = [
                land
                for land in projected["lands"]
                if land["state"] == "owned"
                and land.get("owner", {}).get("id") == row["clan"]["id"]
            ]
            row["owned_count"] = len(held)
            row["value"] = f"{len(held)}/{row['clan']['level'] + 1}"
            row["release_at"] = min(
                (land["controlUntil"] for land in held), default=None
            )
    except (
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        StopIteration,
        OverflowError,
    ):
        return None
    return {
        "snapshot": projected,
        "clan_id": clan_id,
        "clan": clan_row["clan"]["tag"],
        "captured": region,
        "released": released,
        "at": at,
    }


def active_capture_scenarios(snapshot, now):
    """Independent single-victory branches for observed contenders, not predicted winners."""
    scenarios = []
    for land in snapshot["lands"]:
        if land["state"] != "siege":
            continue
        at = parse_time(land["siegeEndsAt"])
        if at <= now:
            continue
        for standing in land["standings"]:
            result = project_capture(
                snapshot, standing["clan"]["id"], land["region"], at
            )
            if result is not None:
                scenarios.append(result)
    return scenarios


def participation(
    clan_id, target_tier, snapshot, *, opening=None, deadline=None, as_of=None
):
    """Potential admission along known releases; future captures remain unknown."""
    unknown = {"eligible": None, "available_at": None, "reason": "unknown"}
    limits = snapshot.get("land_limits")
    if (
        not isinstance(limits, dict)
        or limits.get("error")
        or not isinstance(limits.get("rows"), list)
    ):
        return unknown
    owned = [
        land
        for land in snapshot["lands"]
        if land["state"] == "owned"
        and isinstance(land.get("owner"), dict)
        and land["owner"].get("id") == clan_id
    ]
    if not owned:
        return {"eligible": True, "available_at": opening or as_of, "reason": "slot"}
    limit_row = next(
        (
            row
            for row in limits["rows"]
            if isinstance(row, dict)
            and isinstance(row.get("clan"), dict)
            and row["clan"].get("id") == clan_id
        ),
        None,
    )
    if limit_row is None or type(limit_row["clan"].get("level")) is not int:
        return unknown
    if limit_row.get("owned_count") != len(owned):
        return unknown
    cap = limit_row["clan"]["level"] + 1
    if cap <= 0 or len(owned) > cap:
        return unknown

    def reason(holdings):
        if len(holdings) < cap:
            return "slot"
        if type(target_tier) is int and any(
            type(land.get("baseYieldRep")) is int and land["baseYieldRep"] < target_tier
            for land in holdings
        ):
            return "rarity"
        return None

    current_reason = reason(owned)
    start = (
        max(opening, as_of)
        if opening is not None and as_of is not None
        else opening or as_of
    )
    if start is None:
        unknown_tiers = type(target_tier) is not int or any(
            type(land.get("baseYieldRep")) is not int for land in owned
        )
        return {
            "eligible": True if current_reason else None if unknown_tiers else False,
            "available_at": None,
            "reason": current_reason or "limit",
        }
    releases, missing_dates = {}, False
    for land in owned:
        try:
            releases[land["region"]] = parse_time(land["controlUntil"])
        except (AttributeError, KeyError, TypeError, ValueError):
            missing_dates = True
    events = {start}
    if deadline is not None:
        events.update(end for end in releases.values() if start < end < deadline)
    for event in sorted(events):
        if deadline is not None and event >= deadline:
            continue
        remaining = [
            land
            for land in owned
            if land["region"] not in releases or releases[land["region"]] > event
        ]
        admission = reason(remaining)
        if admission:
            return {
                "eligible": True,
                "available_at": event,
                "reason": "release"
                if len(remaining) < len(owned) and (event > start or not current_reason)
                else admission,
            }
    unknown_tiers = type(target_tier) is not int or any(
        type(land.get("baseYieldRep")) is not int for land in owned
    )
    if deadline is None or missing_dates or unknown_tiers:
        return unknown
    return {"eligible": False, "available_at": None, "reason": "limit_until_end"}


def eligible(
    clan_id, target_tier, snapshot, *, opening=None, deadline=None, as_of=None
):
    return participation(
        clan_id, target_tier, snapshot, opening=opening, deadline=deadline, as_of=as_of
    )["eligible"]


def clan_baseline(clan, region, tier):
    baseline = quantile(clan["all"], 0.75)
    same_tier = clan["by_tier"].get(tier, [])
    if len(same_tier) >= 3:
        baseline = math.ceil(
            (3 * baseline + len(same_tier) * quantile(same_tier, 0.75))
            / (3 + len(same_tier))
        )
    local = clan["by_region"].get(region, [])
    if len(local) >= 3:
        baseline = math.ceil(
            (3 * baseline + len(local) * quantile(local, 0.75)) / (3 + len(local))
        )
    return baseline
