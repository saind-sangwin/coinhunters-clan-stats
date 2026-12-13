"""Compute weekly statistics from stored observations."""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

from .contributions import timestamp

WEEK = 604800
MONDAY = 4 * 86400


def monday(at):
    return int((at - MONDAY) // WEEK) * WEEK + MONDAY


def valid(raw, clan):
    r = json.loads(raw)
    people = r.get("members") or []
    if (
        r.get("id") != clan
        or r.get("membersCount", len(people)) != len(people)
        or not people
        or len({m.get("userId") for m in people}) != len(people)
        or any(
            not m.get("userId")
            or type(m.get("weeklyPoints")) != int
            or m["weeklyPoints"] < 0
            for m in people
        )
    ):
        return None
    return {
        m["userId"]: dict(
            name=m["user"].get("name") or "Участник",
            points=m["weeklyPoints"],
            title=m.get("title") or "",
            joined=m.get("joinedAt"),
        )
        for m in people
    }


def boundary(db, clan, edge, now):
    # Detect a drop among the same players, ignoring departures. During the
    # Monday transition use the last valid observation before that drop.
    before = db.execute(
        """SELECT at,payload FROM contribution_snapshots WHERE clan=?
        AND kind='roster' AND at<? ORDER BY at DESC LIMIT 12""",
        (clan, edge),
    ).fetchall()
    last = next(((t, p) for t, raw in before if (p := valid(raw, clan))), None)
    if not last or edge - last[0] > 3 * 3600:
        return edge, False
    for at, raw in db.execute(
        """SELECT at,payload FROM contribution_snapshots WHERE clan=?
        AND kind='roster' AND at>=? AND at<=? ORDER BY at""",
        (clan, edge, min(edge + 7200, now)),
    ):
        p = valid(raw, clan)
        if not p:
            continue
        common = [k for k in p.keys() & last[1].keys() if last[1][k]["points"] > 0]
        drops = sum(p[k]["points"] < last[1][k]["points"] for k in common)
        if drops and drops * 2 >= len(common):
            return at, at - last[0] <= 600
        last = at, p
    return edge, False


def load_weeks(db, clan, now):
    first = db.execute(
        "SELECT min(at) FROM contribution_snapshots WHERE clan=? AND kind='roster'",
        (clan,),
    ).fetchone()[0]
    if first is None:
        return []
    current = monday(now)
    start = max(monday(first), current - 51 * WEEK)
    edges = {e: boundary(db, clan, e, now) for e in range(start, current + 1, WEEK)}
    waiting = (
        now - current < 7200 and edges[current] == (current, False) and first < current
    )
    if waiting:
        edges[current] = (now + 1, False)
    weeks = []
    gaps = [
        json.loads(p)
        for (p,) in db.execute(
            """SELECT payload FROM contribution_snapshots
        WHERE clan=? AND kind IN ('roster_gap','ledger_gap','mission_gap') AND at>=?""",
            (clan, start),
        )
    ]
    for e in range(current, start - 1, -WEEK):
        a, ok = edges[e]
        end, closed = edges.get(e + WEEK, (now + 1, True))
        times = [
            x[0]
            for x in db.execute(
                """SELECT at FROM contribution_snapshots WHERE
            clan=? AND kind='roster' AND at>=? AND at<? ORDER BY at""",
                (clan, a, end),
            )
        ]
        gap = (
            not ok
            or not closed
            or not times
            or times[0] - a > 600
            or end - times[-1] > 600
            or any(y - x > 600 for x, y in zip(times, times[1:]))
            or any(g["start"] < end and g["end"] > a for g in gaps)
        )
        people = {}
        at = None
        for t, raw in db.execute(
            """SELECT at,payload FROM contribution_snapshots WHERE clan=?
                AND kind='roster' AND at>=? AND at<? ORDER BY at DESC""",
            (clan, a, end),
        ):
            people = valid(raw, clan)
            if people:
                at = t
                break
            gap = True
        weeks.append(
            dict(
                week=e,
                start=a,
                end=end,
                at=at,
                partial=gap,
                waiting=waiting and e == current,
                total=sum(m["points"] for m in (people or {}).values())
                if people
                else None,
                members=people or {},
            )
        )
    return weeks


def income(db, clan, weeks):
    for w in weeks:
        sums = defaultdict(float)
        for (raw,) in db.execute(
            "SELECT payload FROM contribution_events WHERE clan=? AND at>=? AND at<?",
            (clan, w["start"], w["end"]),
        ):
            event = json.loads(raw)
            if event.get("type") in ("mission-completed", "land-yield") and event.get(
                "currency"
            ) in ("hunt", "reputation"):
                sums[event["currency"]] += float(event["amount"])
                sums[event["type"] + "-" + event["currency"]] += float(event["amount"])
        w["income"] = dict(sums)


def classify(db, clan, region, starts, ends, log, winner, margin):
    # Only a verified final roster can establish a place. Never assume that
    # the first observed priority applied to older hits.
    rows = db.execute(
        """SELECT at,payload FROM contribution_snapshots WHERE clan=? AND kind=?
        AND at>=? AND at<=? ORDER BY at""",
        (clan, "siege:" + region, starts - 2, ends + 4 * 86400),
    )
    reports = []
    for at, raw in rows:
        r = json.loads(raw)
        if not r.get("from") or abs(timestamp(r["from"]) - starts) > 0.01:
            continue
        reports.append((at, r))
        if r.get("to") and abs(timestamp(r["to"]) - ends) < 1:
            break
    if (
        not reports
        or not reports[-1][1].get("to")
        or abs(timestamp(reports[-1][1]["to"]) - ends) >= 1
    ):
        return
    r = reports[-1][1]
    damage = Counter()
    for u in r["attackers"]:
        cid = (u.get("clan") or {}).get("id")
        if cid:
            damage[cid] += u["damage"]
    valid_result = (
        winner
        and damage[winner["clanId"]] == winner["damage"]
        and sum(u["damage"] for u in r["attackers"]) == r["totalDamage"]
        and len(r["attackers"]) == r["attackerCount"]
    )
    place = 1 + sum(x > damage[clan] for x in damage.values()) if valid_result else None
    won = winner["clanId"] == clan if valid_result else None
    gap = (
        max(0, 1 - damage[clan] / winner["damage"])
        if valid_result and winner["damage"]
        else None
    )
    changes = log.get(region + "/" + r["from"], {}).get("changes", [])
    fight = won or gap is not None and gap * 100 <= margin + 1e-6
    prior = starts
    seen = {}
    by_player = defaultdict(Counter)
    for at, s in reports:
        end = min(at, ends)
        order = next((x[1] for x in reversed(changes) if x[0] <= prior), None)
        if any(prior < x[0] < end for x in changes):
            order = None
        for u in s["attackers"]:
            if (u.get("clan") or {}).get("id") != clan:
                continue
            uid = u["userId"]
            change = u["damage"] - seen.get(uid, 0)
            seen[uid] = u["damage"]
            category = (
                "useful"
                if order in (1, 2) or fight and order != -1
                else "other"
                if valid_result and order in (0, 3)
                else "unknown"
            )
            by_player[uid][category] += change
            if order in (1, 2) or fight or place in (1, 2):
                by_player[uid]["wide"] += change
        prior = end
    return dict(
        place=place,
        won=won,
        damage=damage[clan],
        gap=gap,
        changes=changes,
        winner=winner.get("tag") if winner else None,
        players=by_player,
    )


def battles(db, clan, week, log, margin):
    start, end = week["start"], week["end"]
    rows = db.execute(
        """SELECT region,starts,ends,user_id,name,damage,hits FROM contribution_sieges
            WHERE clan=? AND ends>=? AND ends<? ORDER BY ends DESC""",
        (clan, start, end),
    )
    events = {}
    stats = {}
    history = {}
    for region, starts, ends, uid, name, dmg, hits in rows:
        event = region, starts
        if event not in events:
            if region not in history:
                raw = db.execute(
                    "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind=? ORDER BY at DESC LIMIT 1",
                    (clan, "siege_history:" + region),
                ).fetchone()
                history[region] = json.loads(raw[0]) if raw else []
            winner = next(
                (x for x in history[region] if abs(timestamp(x["wonAt"]) - ends) < 1),
                None,
            )
            report = classify(db, clan, region, starts, ends, log, winner, margin)
            events[event] = dict(
                region=region, end=ends, place=None, won=None, changes=[], players={}
            ) | (report or {})
        e = events[event]
        p = stats.setdefault(
            uid,
            dict(name=name, damage=0, useful=0, other=0, unknown=0, wide=0, rows=[]),
        )
        v = e["players"].get(uid, {})
        if (
            starts < start
            or sum(v.get(k, 0) for k in ("useful", "other", "unknown")) != dmg
            or any(n < 0 for n in v.values())
        ):
            v = {"unknown": dmg}
        p["damage"] += dmg
        for k in ("useful", "other", "unknown", "wide"):
            p[k] += v.get(k, 0)
        p["rows"].append(dict(region=region, damage=dmg, hits=hits, at=ends, **v))
    # An order remains auditable even if the clan never entered this siege.
    for k, details in log.items():
        if not start <= details["end"] < end:
            continue
        region, stamp = k.split("/", 1)
        begins = timestamp(stamp)
        if (region, begins) in events:
            continue
        raw = db.execute(
            "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind=? ORDER BY at DESC LIMIT 1",
            (clan, "siege_history:" + region),
        ).fetchone()
        winner = (
            next(
                (
                    x
                    for x in json.loads(raw[0])
                    if abs(timestamp(x["wonAt"]) - details["end"]) < 1
                ),
                None,
            )
            if raw
            else None
        )
        report = classify(db, clan, region, begins, details["end"], log, winner, margin)
        entry = dict(
            region=region,
            end=details["end"],
            place=None,
            won=None,
            changes=details["changes"],
            players={},
        )
        if report:
            entry.update(report)
            if not entry["damage"]:
                entry["place"] = None
        events[(region, begins)] = entry
    for e in events.values():
        e.pop("players")
    return sorted(events.values(), key=lambda x: -x["end"]), stats


def mission_week(db, clan, w, aliases):
    """The ledger dates individual deposits. Mission snapshots are cumulative."""
    start, end = w["start"], w["end"]
    health = db.execute(
        "SELECT first,last FROM contribution_health WHERE clan=? AND source='ledger'",
        (clan,),
    ).fetchone()
    observed = bool(
        health and health[0] and health[1] and health[0] < end and health[1] >= start
    )
    partial = (
        w["partial"] or not observed or health[0] > start + 600 or health[1] < end - 600
    )
    totals = Counter()
    players = {}
    tasks = {}
    for at, raw in db.execute(
        "SELECT at,payload FROM contribution_events WHERE clan=? AND at>=? AND at<? ORDER BY at,id",
        (clan, start, end),
    ):
        ev = json.loads(raw)
        if ev.get("type") != "mission-contribution":
            continue
        info = ev.get("info") or {}
        points = info.get("points")
        if type(points) not in (int, float) or points < 0:
            partial = True
            continue
        key = info.get("missionKey") or "mission"
        tid = info.get("missionId") or key
        value = Counter(
            points=points,
            coins=info.get("coins") or 0,
            items=sum(item.get("amount", 0) for item in info.get("items") or []),
        )
        totals.update(value)
        if tid not in tasks:
            tasks[tid] = dict(key=key, at=at, points=0, coins=0, items=0)
        for field, n in value.items():
            tasks[tid][field] += n
        name = ev.get("actorName") or ""
        candidates = aliases.get(name.casefold(), set())
        if len(candidates) != 1:
            totals["unassigned"] += points
            partial = True
            continue
        uid = next(iter(candidates))
        player = players.setdefault(
            uid, dict(name=name, points=0, coins=0, items=0, tasks={})
        )
        task = player["tasks"].setdefault(
            tid, dict(key=key, at=at, points=0, coins=0, items=0)
        )
        for field, n in value.items():
            task[field] += n
            player[field] += n
    for player in players.values():
        player["tasks"] = list(player["tasks"].values())
    return dict(
        total=totals["points"] if observed or tasks else None,
        partial=partial,
        coins=totals["coins"],
        items=totals["items"],
        unassigned=totals["unassigned"],
        tasks=list(tasks.values()),
        count=len(players),
    ), players


def mission_comparison(db, clan, chosen, prior):
    aliases = defaultdict(set)
    for uid, name in db.execute(
        "SELECT user_id,name FROM contribution_aliases WHERE clan=?", (clan,)
    ):
        if name:
            aliases[name.casefold()].add(uid)
    summary, players = mission_week(db, clan, chosen, aliases)
    previous, old = mission_week(db, clan, prior, aliases) if prior else (None, {})
    rows = []
    for uid in players.keys() | old.keys():
        profile = (
            chosen["members"].get(uid)
            or (prior["members"].get(uid) if prior else None)
            or players.get(uid)
            or old[uid]
        )

        def score(week, info, entries):
            if uid in entries:
                return entries[uid]["points"]
            if week and not info["partial"] and uid in week["members"]:
                return 0
            return None

        row = players.get(uid, {})
        rows.append(
            dict(
                name=profile["name"],
                title=profile.get("title"),
                points=score(chosen, summary, players),
                previous=score(prior, previous, old),
                coins=row.get("coins"),
                items=row.get("items"),
                tasks=row.get("tasks", []),
                previousTasks=old.get(uid, {}).get("tasks", []),
            )
        )
    summary["people"] = sorted(
        rows, key=lambda x: (-(x["points"] or 0), x["name"].casefold())
    )
    summary["previous"] = previous
    return summary


def report(db, clan, now, index, compare, log, margin):
    weeks = load_weeks(db, clan, now)
    if not weeks:
        return dict(periods=[], people=[], events=[])
    if not 0 <= index < len(weeks):
        raise ValueError()
    income(db, clan, weeks)
    chosen = weeks[index]
    prior = weeks[compare] if 0 <= compare < len(weeks) else None
    events, stats = battles(db, clan, chosen, log, margin)
    members = chosen["members"]
    old = prior["members"] if prior else {}
    people = []
    for uid in members.keys() | old.keys() | stats.keys():
        member = members.get(uid, {})
        p = stats.get(
            uid, dict(damage=0, useful=0, other=0, unknown=0, wide=0, rows=[])
        )
        people.append(
            {
                **p,
                **member,
                "name": member.get("name") or p.get("name") or old[uid]["name"],
                "previous": old.get(uid, {}).get("points"),
            }
        )
    mission = mission_comparison(db, clan, chosen, prior)
    for w in weeks:
        del w["members"]
    return dict(
        periods=weeks,
        missions=mission,
        people=sorted(people, key=lambda p: -(p.get("points") or 0)),
        events=events,
    )


def readonly(path, *args):
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    ) as db:
        db.execute("BEGIN")
        return report(db, *args)
