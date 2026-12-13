"""Read-only siege routing. All durations are seconds; deadlines are absolute UTC."""

import heapq
import math
import re
import time
from datetime import datetime, timezone
from html import escape

from .common import MonitorError
from .location_icons import location_html, read_location_emojis
from .map_rules import compatible, edge, entry_cost
from .pagination import EMOJI_LIMIT
from .render import NAMES, countdown_html, parse_time

DEFAULT_HOP = 90 * 60
COMMAND = re.compile(r"^/sieges(?:@([A-Za-z0-9_]+))?\s*$", re.I)


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def timing_table(recipes, equipment=()):
    table, bases = {}, {}
    for row in recipes:
        name = row["name"]
        base = row.get("base", {}).get("farmTime")
        if positive(base):
            bases[name] = base * 60
        level = row.get("userLevel")
        if row.get("isUserOwn") and type(level) is int:
            for n, field in [(level, "farmTime"), (level + 1, "nextFarmTime")]:
                if positive(row.get(field)):
                    table[f"{name}:{n}"] = row[field] * 60
    for row in equipment:
        if row.get("kind") == "WEAPONS" and positive(
            row.get("stats", {}).get("farmTime")
        ):
            table[f"{row['name']}:{row['level']}"] = row["stats"]["farmTime"] * 60
    return table, bases


def durations(user, table, bases, equipment=()):
    guns = [
        w for w in equipment if w.get("name") == "ak420" and not w.get("isOnMarket")
    ]
    known = [
        w["stats"]["farmTime"] * 60
        for w in guns
        if positive(w.get("stats", {}).get("farmTime"))
    ]
    if user.get("weapon") == "ak420":
        value = table.get(f"ak420:{user.get('weaponLevel')}")
        if value:
            known.append(value)
    hop = min(known) if known else DEFAULT_HOP
    reserve = table.get(f"{user.get('weapon')}:{user.get('weaponLevel')}")
    estimated = reserve is None
    if reserve is None:
        reserve = bases.get(user.get("weapon"))
    return hop, reserve, not known, estimated


def build_graph(regions, shelters, hop, ak_level=0):
    cells = {r["name"]: r for r in regions}
    condos = {s["region"] for s in shelters if not s.get("isOnMarket")}
    gun = {"name": "ak420", "level": ak_level}
    graph = {name: {} for name in cells}
    for source, a in cells.items():
        for target, b in cells.items():
            if source == target or target == "training-camp":
                continue
            # Unknown paid access and consumables cannot be assumed for clan members.
            if not compatible(b, gun) or entry_cost(b) != 0:
                continue
            if edge(a, b, condos):
                graph[source][target] = hop
    return graph


def shortest(graph, source):
    found, queue = {}, [(0, source, [source])]
    while queue:
        seconds, node, path = heapq.heappop(queue)
        if node in found:
            continue
        found[node] = (seconds, path)
        for nxt, duration in sorted(graph.get(node, {}).items()):
            if nxt not in found:
                heapq.heappush(queue, (seconds + duration, nxt, path + [nxt]))
    return found


def category(seconds, reserve, deadline, now):
    if seconds is None or now + seconds >= deadline:
        return "late"
    if reserve is not None and now + seconds + reserve < deadline:
        return "safe"
    return "possible"


def deadlines(lands):
    result = {}
    for land in lands:
        if land.get("state") == "siege" and land.get("siegeEndsAt"):
            result[land["region"]] = parse_time(land["siegeEndsAt"]).timestamp()
        elif land.get("state") == "free":
            result[land["region"]] = None
    return result


def best_tour(graph, source, reserve, ends, now, width=96):
    """Bounded beam search, not a claim of a globally optimal solution.

    Every intermediate node is a visit. Dominance retains alternate useful detours.
    One route per player prevents simultaneous incompatible assignments.
    """
    active = {k: v for k, v in ends.items() if v is not None and v > now}
    if not active or source not in graph:
        return []
    horizon = max(active.values()) - now
    minimum = min(
        (v for es in graph.values() for v in es.values()), default=DEFAULT_HOP
    )
    steps = min(48, math.ceil(horizon / minimum))
    initial = (
        [(source, 0, category(0, reserve, active[source], now))]
        if source in active
        else []
    )
    beam = [
        (source, 0, [source], initial, frozenset([source]) if initial else frozenset())
    ]

    def score(row):
        visits = row[3]
        return (sum(v[2] == "safe" for v in visits), len(visits), -row[1])

    best = beam[0]
    seen = {}
    for _ in range(steps):
        candidates = []
        for node, elapsed, path, visits, hit in beam:
            for nxt, duration in sorted(graph.get(node, {}).items()):
                arrival = elapsed + duration
                if arrival >= horizon:
                    continue
                new_visits, new_hit = visits, hit
                if nxt in active and nxt not in hit:
                    status = category(arrival, reserve, active[nxt], now)
                    if status != "late":
                        new_visits = visits + [(nxt, arrival, status)]
                        new_hit = hit | {nxt}
                row = (nxt, arrival, path + [nxt], new_visits, new_hit)
                key = (nxt, new_hit, sum(v[2] == "safe" for v in new_visits))
                if seen.get(key, float("inf")) <= arrival:
                    continue
                seen[key] = arrival
                candidates.append(row)
                if score(row) > score(best):
                    best = row
        beam = sorted(candidates, key=score, reverse=True)[:width]
        if not beam:
            break
    elapsed, prefixes = 0, {0: [source]}
    for a, b in zip(best[2], best[2][1:]):
        elapsed += graph[a][b]
        prefixes[elapsed] = best[2][: len(prefixes) + 1]
    return [
        {"region": r, "seconds": s, "status": c, "path": prefixes[s]}
        for r, s, c in best[3]
    ]


def calculate(snapshot, now=None, tours=False):
    now = time.time() if now is None else now
    ends = deadlines(snapshot["lands"])
    result = {
        "at": snapshot["at"],
        "total": len(snapshot["members"]),
        "targets": {},
        "players": [],
    }
    for region, end in ends.items():
        if end is None or end > now:
            result["targets"][region] = {
                "safe": [],
                "possible": [],
                "late": [],
                "unknown": [],
                "free": end is None,
                "ends_at": end,
            }
    for member in snapshot["members"]:
        user = member["user"]
        uid = member["userId"]
        inv = snapshot["shelters"].get(uid, {})
        hop, reserve, fallback, estimated = durations(
            user, snapshot["times"], snapshot["bases"], member.get("equipment", [])
        )
        player = {
            "id": uid,
            "name": user.get("name") or uid,
            "hop": hop,
            "reserve": reserve,
            "fallback": fallback,
            "estimated": estimated,
            "tour": [],
        }
        result["players"].append(player)
        if inv.get("status") != "ok" or not user.get("currentRegion"):
            for target in result["targets"].values():
                target["unknown"].append(player)
            continue
        graph = build_graph(
            snapshot["regions"],
            inv["shelters"],
            hop,
            user.get("weaponLevel", 0) if user.get("weapon") == "ak420" else 0,
        )
        source = user["currentRegion"]
        if source not in graph:
            for target in result["targets"].values():
                target["unknown"].append(player)
            continue
        paths = shortest(graph, source)
        for region, target in result["targets"].items():
            seconds, path = paths.get(region, (None, []))
            status = (
                "unknown"
                if target["free"]
                else category(
                    seconds, None if estimated else reserve, ends[region], now
                )
            )
            target[status].append({**player, "seconds": seconds, "path": path})
        if tours:
            player["tour"] = best_tour(
                graph, source, None if estimated else reserve, ends, now
            )
    return result


def mention(player):
    name = str(player["name"]).lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9_]{1,32}", name):
        return f'<a href="https://t.me/{name}">@{escape(name)}</a>'
    return escape(name)


def target_html(report, region):
    if not report or region not in report["targets"]:
        return "<p>Маршруты пока не рассчитаны. Обновите через /sieges.</p>"
    t = report["targets"][region]
    stamp = datetime.fromtimestamp(report["at"], timezone.utc).strftime(
        "%d.%m %H:%M UTC"
    )
    parts = [
        f"<h3>Доступность цели · игроков {report['total']}</h3><p>Снимок: {stamp}</p>"
    ]
    if t["free"]:
        return (
            "".join(parts) + "<p>Свободная территория: дедлайн осады ещё не задан.</p>"
        )
    for key, label in [
        ("safe", "✅ Успевают с запасом"),
        ("possible", "⚠️ Могут успеть"),
        ("unknown", "❔ Нет полных данных"),
    ]:
        players = t[key]
        parts.append(
            f"<p><b>{label}: {len(players)}</b><br>"
            + (", ".join(mention(p) for p in players) or "—")
            + "</p>"
        )
    parts.append(
        f"<p>Не успевают по расчёту: {len(t['late'])}. "
        "Запас — полный текущий рейд; его остаток неизвестен. "
        "Неизвестный AK-420: 90 мин/переход. Неточное время текущего оружия — только ⚠️. "
        "Это прогноз, не подтверждение участия.</p>"
    )
    return "".join(parts)


async def collect(state, game, cfg, lands, force=False):
    from . import contributions
    from .shelters import collect_shelters, member_records

    cached = state.get("siege_routes_snapshot")
    if (
        not force
        and cached
        and cached.get("clan") == cfg.get("own_clan_id")
        and time.time() - cached["at"] < 300
    ):
        return {**cached, "lands": lands}
    roster = await contributions.get(game, "/clan")
    from .members import roster_names

    roster_names(roster, cfg)
    started = time.time()
    regions = await contributions.get(game, "/map")
    recipes = await contributions.get(game, "/craft/WEAPONS")
    equipment = await contributions.get(game, "/equipment")
    own_user = await contributions.get(game, "/user")
    inventory = state.get("clan_shelters", {})
    if not (
        inventory.get("clan_id") == roster["id"]
        and inventory.get("complete")
        and started - inventory.get("roster_at", 0) < 60
        and set(inventory.get("members", {}))
        == {m["userId"] for m in roster["members"]}
    ):
        inventory = await collect_shelters(
            game,
            {
                "id": roster["id"],
                "tag": roster["tag"],
                "at": started,
                "members": member_records(roster),
            },
            inventory,
        )
    times, bases = timing_table(recipes, equipment)
    members = []
    for member in roster["members"]:
        user = member["user"]
        members.append(
            {
                "userId": member["userId"],
                "user": {
                    k: user.get(k)
                    for k in ("name", "currentRegion", "weapon", "weaponLevel")
                },
                "equipment": equipment if member["userId"] == own_user["id"] else [],
            }
        )
    if not isinstance(regions, list) or any(
        not all(type(r.get(k)) is int for k in ("rowIndex", "columnIndex"))
        for r in regions
    ):
        raise MonitorError("Map schema unavailable for siege routing.")
    snapshot = {
        "at": started,
        "clan": roster["id"],
        "members": members,
        "regions": regions,
        "shelters": inventory["members"],
        "times": times,
        "bases": bases,
        "lands": lands,
    }
    state.set("siege_routes_snapshot", snapshot)
    return snapshot


def recommendations(report):
    stamp = datetime.fromtimestamp(report["at"], timezone.utc).strftime(
        "%d.%m %H:%M UTC"
    )
    icons = read_location_emojis()
    now = datetime.now(timezone.utc)

    def location(region):
        return (
            location_html(region, icons) + " " + escape(NAMES.get(region, region))
        ).strip()

    players = report["players"]
    involved = sum(bool(p["tour"]) for p in players)
    parts = [
        f"<h2>🎯 Рекомендации по осадам</h2><p>Снимок: {stamp}</p>"
        f"<p><b>Всего игроков: {report['total']}</b><br>Могут посетить осады: <b>{involved}</b></p>",
        "<p>✅ С запасом · ⚠️ Могут успеть · ❔ Нет данных</p>",
    ]
    ranked = sorted(
        report["targets"].items(),
        key=lambda row: (-len(row[1]["safe"]), -len(row[1]["possible"]), row[0]),
    )
    header = "".join(parts)
    footer = "<p><i>Цели — альтернативы. ⚠️ зависит от остатка рейда и точности данных.</i></p>"
    table = '<table bordered striped compact><tr><th>Локация</th><th align="center">Осталось</th><th>✅</th><th>⚠️</th><th>❔</th></tr>'
    continuation = "<h2>🎯 Рекомендации по осадам · продолжение</h2>"
    rows = []
    for region, t in ranked:
        name = location(region)
        if t["free"]:
            row = (
                f"<tr><td><b>{name}</b><br>Свободна · срок осады не задан</td>"
                '<td align="center">—</td><td>—</td><td>—</td><td>—</td></tr>'
            )
        else:
            end = t.get("ends_at")
            clock = (
                countdown_html(datetime.fromtimestamp(end, timezone.utc), now)
                if end is not None
                else "—"
            )
            row = (
                f'<tr><td><b>{name}</b></td><td align="center" valign="middle">{clock}</td><td>{len(t["safe"])}</td>'
                f"<td>{len(t['possible'])}</td><td>{len(t['unknown'])}</td></tr>"
            )
        rows.append(row)
    if not rows:
        return [header + "<p>Доступных целей в текущем снимке нет.</p>" + footer]
    pages, selected = [], []

    def render(rows, first):
        return (
            (header if first else continuation)
            + table
            + "".join(rows)
            + "</table>"
            + footer
        )

    def fits(html):
        return (
            len(html) <= 11000 and len(re.findall(r"<tg-emoji\b", html)) <= EMOJI_LIMIT
        )

    for row in rows:
        candidate = render(selected + [row], not pages)
        if not fits(candidate):
            if not selected:
                raise MonitorError("Siege row exceeds Telegram message limits.")
            pages.append(render(selected, not pages))
            selected = []
            if not fits(render([row], False)):
                raise MonitorError("Siege row exceeds Telegram message limits.")
        selected.append(row)
    pages.append(render(selected, not pages))
    return pages
