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
