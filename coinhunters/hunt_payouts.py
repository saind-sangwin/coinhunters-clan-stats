"""Pure payout planning. Never performs transfers."""

import json
from collections import defaultdict
from hashlib import sha256
from html import escape


def allocate(mission, *, gold=None):
    if mission.get("status") != "completed" or not mission.get("completedAt"):
        raise ValueError("Нет подтверждённого завершения задания.")
    total = mission.get("paidHunt")
    people = mission.get("contributors") or []
    if type(total) is not int or total <= 0:
        raise ValueError("Нет подтверждённой целой награды paidHunt.")
    if not people or any(
        not p.get("userId") or type(p.get("points")) is not int or p["points"] < 0
        for p in people
    ):
        raise ValueError("Неполные данные участников.")
    if len({p["userId"] for p in people}) != len(people):
        raise ValueError("Повторяющиеся ID участников.")
    points = sum(p["points"] for p in people)
    if (
        not points
        or points != mission.get("progressPoints")
        or points < mission.get("requiredPoints", points)
    ):
        raise ValueError("Сумма вклада не совпадает с итогом задания.")
    rows = [
        dict(
            user_id=p["userId"],
            name=p.get("name") or p["userId"],
            points=p["points"],
            amount=total * p["points"] // points,
            remainder=total * p["points"] % points,
        )
        for p in people
    ]
    if gold is None:
        gold = {}

    def priority(row):
        uid = row["user_id"]
        draw = sha256(f"{mission['id']}:{uid}".encode()).digest()
        return (-row["remainder"], -gold.get(uid, 0), draw)

    rows.sort(key=priority)
    for row in rows[: total - sum(r["amount"] for r in rows)]:
        row["amount"] += 1
    for row in rows:
        q, r = divmod(row["amount"], 5)
        row["batches"] = ([5] * q) + ([r] if r else [])
    return sorted(rows, key=lambda r: (-r["amount"], r["user_id"]))


def cycle_plan(state, clan, mission):
    from .contributions import timestamp

    CYCLE = 3 * 86400
    end = timestamp(mission["expiresAt"])
    owners = defaultdict(set)
    for uid, name in state.db.execute(
        "SELECT user_id,name FROM contribution_aliases WHERE clan=?", (clan,)
    ):
        owners[name].add(uid)
    for player in mission["contributors"]:
        if player.get("name"):
            owners[player["name"]].add(player["userId"])
    gold = defaultdict(int)
    for (raw,) in state.db.execute(
        "SELECT payload FROM contribution_events WHERE clan=? AND at>=? AND at<?",
        (clan, end - CYCLE, end),
    ):
        event = json.loads(raw)
        if event["type"] != "contribution" or event["currency"] != "coins":
            continue
        candidates = owners.get(event.get("actorName"), set())
        if len(candidates) == 1:
            gold[next(iter(candidates))] += event["amount"]
    return {
        "rows": allocate(mission, gold=gold),
        "gold": dict(gold),
        "completed": mission["completedAt"],
    }


def render_plan(state, mission_id="", *, data_only=False, clan_name=""):
    from .contributions import schema

    schema(state)
    clan = state.get("contribution_clan")
    selected = None
    for (payload,) in state.db.execute(
        "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind='mission' ORDER BY at DESC",
        (clan,),
    ):
        mission = json.loads(payload).get("mission") or {}
        if mission_id and mission.get("id") != mission_id:
            continue
        if mission.get("status") == "completed":
            selected = mission
            break
    if selected is None:
        data = dict(
            message="Пока нет завершённого задания с подтверждённым итогом.",
            clan=clan_name,
        )
        return data if data_only else [plan_html(data)]
    try:
        rows = cycle_plan(state, clan, selected)["rows"]
    except ValueError as exc:
        data = dict(message=f"Расчёт недоступен. {exc}", clan=clan_name)
        return data if data_only else [plan_html(data)]
    title = {
        "scrap-drive": "Сбор лома",
        "supply-run": "Снабжение",
        "war-chest": "Военная казна",
    }.get(selected.get("key"), "Задание клана")
    total_points = sum(row["points"] for row in rows)
    data = dict(
        name=title,
        clan=clan_name,
        total=selected["paidHunt"],
        points=total_points,
        rows=[
            dict(
                name=(r["name"] if r["name"] != r["user_id"] else f"Участник {i}"),
                amount=r["amount"],
                points=r["points"],
                batches=r["batches"],
            )
            for i, r in enumerate(rows, 1)
        ],
    )
    return data if data_only else [plan_html(data)]


def plan_history(state, clan, now):
    """Four consecutive game cycles, including missing cycles. No transfers."""
    from .contributions import timestamp

    CYCLE = 3 * 86400
    from .statistics_menu import MISSIONS

    snapshots, finals = {}, {}
    anchor = None
    for (raw,) in state.db.execute(
        "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind='mission' ORDER BY at DESC",
        (clan,),
    ):
        payload = json.loads(raw)
        previous = payload.get("previous") or {}
        if previous.get("endedAt"):
            try:
                finals.setdefault(int(timestamp(previous["endedAt"])), previous)
            except (ValueError, TypeError, AttributeError):
                pass
        m = payload.get("mission") or {}
        try:
            end = int(timestamp(m["expiresAt"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
        if anchor is None:
            anchor = end + ((int(now) - end) // CYCLE + 1) * CYCLE
        if end <= anchor - 4 * CYCLE:
            break
        snapshots.setdefault(end, m)
    if not anchor and finals:
        end = max(finals)
        anchor = end + ((int(now) - end) // CYCLE + 1) * CYCLE
    if not anchor:
        return dict(cycles=[dict(state="missing") for _ in range(4)])
    first = anchor - 4 * CYCLE
    gaps = [
        json.loads(raw)
        for (raw,) in state.db.execute(
            "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind IN ('ledger_gap','mission_gap') AND at>=?",
            (clan, first),
        )
    ]
    health = {
        k: (a, b)
        for k, a, b in state.db.execute(
            "SELECT source,first,last FROM contribution_health WHERE clan=? AND source IN ('ledger','mission')",
            (clan,),
        )
    }
    points = defaultdict(int)
    for (raw,) in state.db.execute(
        "SELECT payload FROM contribution_events WHERE clan=? AND at>=? AND at<=?",
        (clan, first, now),
    ):
        event = json.loads(raw)
        if event.get("type") == "mission-contribution":
            info = event.get("info") or {}
            points[info.get("missionId")] += info.get("points") or 0
    cycles = []
    for i in range(4):
        end = anchor - i * CYCLE
        start = end - CYCLE
        out = dict(start=start, end=end, state="missing")
        cycles.append(out)
        m, final = snapshots.get(end), finals.get(end, {})
        if not m:
            if final:
                out.update(
                    state="summary",
                    name=MISSIONS.get(final.get("key"), "Задание клана"),
                    finished=final.get("status"),
                    paid=final.get("paidHunt"),
                    warnings=[
                        "Сохранился только итог задания. Вклад по участникам неизвестен."
                    ],
                )
            continue
        warnings = []
        until = min(end, now)
        if any(g["start"] < until and g["end"] > start for g in gaps):
            warnings.append("Был перерыв в сборе статистики.")
        if any(
            not health.get(k, (None,))[0] or health[k][0] > start + 600
            for k in ("mission", "ledger")
        ):
            warnings.append("Наблюдения не охватывают начало задания.")
        if any(
            (health.get(k, (0, 0))[1] or 0) < until - 600 for k in ("mission", "ledger")
        ):
            warnings.append("Нет свежих данных к концу периода.")
        progress = m.get("progressPoints")
        players = m.get("contributors") or []
        valid = (
            type(progress) is int
            and progress >= 0
            and isinstance(players, list)
            and all(
                isinstance(p, dict)
                and p.get("userId")
                and type(p.get("points")) is int
                and p["points"] >= 0
                for p in players
            )
            and len({p["userId"] for p in players}) == len(players)
            and sum(p["points"] for p in players) == progress
        )
        if not valid:
            warnings.append("Вклад участников не сходится с итогом задания.")
        if not m.get("id") or points.get(m.get("id"), 0) != progress:
            warnings.append("В журнале и в задании разные суммы очков.")
        out.update(
            name=MISSIONS.get(m.get("key"), "Задание клана"),
            points=progress,
            goal=m.get("requiredPoints"),
            reward=m.get("rewardHunt"),
            warnings=warnings,
            state="active" if i == 0 and m.get("status") == "active" else "unknown",
        )
        if final and (
            final.get("key") != m.get("key")
            or (
                m.get("status") == "completed"
                and (
                    final.get("status") != "completed"
                    or final.get("paidHunt") != m.get("paidHunt")
                )
            )
        ):
            warnings.append("Снимок задания не совпадает с итогом игры.")
            out["state"] = "unknown"
        elif i and (final or m).get("status") == "expired":
            out["state"] = "expired"
            goal, fraction = out["goal"], final.get("progress")
            if (
                valid
                and goal
                and isinstance(fraction, (int, float))
                and abs(progress / goal - fraction) > 0.00001
            ):
                warnings.append("Прогресс в последнем снимке отличается от итога игры.")
        elif (
            m.get("status") == "completed"
            and valid
            and m.get("id")
            and m.get("completedAt")
            and m.get("paidHunt")
        ):
            try:
                plan = render_plan(state, m["id"], data_only=True)
                if plan.get("rows"):
                    out.update(state="completed", plan=plan)
                    continue
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        if out["state"] == "unknown":
            warnings.append("Итог и награда не подтверждены.")
        if valid:
            out["people"] = [
                dict(
                    name=p.get("name")
                    if p.get("name") and p["name"] != p["userId"]
                    else f"Участник {j}",
                    points=p["points"],
                )
                for j, p in enumerate(sorted(players, key=lambda p: -p["points"]), 1)
            ]
    return dict(cycles=cycles)


def plan_html(data):
    heading = "💰 Доли HUNT" + (
        " · " + escape(data["clan"]) if data.get("clan") else ""
    )
    lines = [f"<h3>{heading}</h3>"]
    if data.get("message"):
        return lines[0] + "<p>" + escape(data["message"]) + "</p>"
    rows, total_points = data["rows"], data["points"]
    lines.append(
        f"<p>✅ {escape(data['name'])}<br>Награда · <b>{data['total']} HUNT</b> · участников {len(rows)}</p>"
    )
    lines.append(
        "<table bordered striped compact><tr><th>Участник</th><th>Вклад</th><th>Доля</th><th>HUNT</th><th>Раздачи</th></tr>"
    )
    for index, row in enumerate(rows, 1):
        q, r = divmod(row["amount"], 5)
        parts = ([("5" if q == 1 else f"{q} × 5")] if q else []) + (
            [str(r)] if r else []
        )
        name = escape(str(row["name"]))
        share = (
            f"{row['points'] / total_points * 100:.1f}".rstrip("0")
            .rstrip(".")
            .replace(".", ",")
        )
        lines.append(
            f"<tr><td>{name}</td><td>{row['points']} очк.</td>"
            f"<td>{share}%</td><td><b>{row['amount']}</b></td>"
            f"<td>{' + '.join(parts) or '—'}</td></tr>"
        )
    lines.append("</table>")
    lines.append(
        "<p>Суммы округлены до целых с сохранением всей награды. За раз — не больше 5 HUNT.</p>"
        "<p>ℹ️ Уже сделанные выплаты из долей не вычтены.</p>"
    )
    return "".join(lines)
