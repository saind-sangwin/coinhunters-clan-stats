import json
from html import escape

from . import contributions, hunt_payouts
from .common import MonitorError

METRICS = {
    "missions": ("Задания", "очк."),
    "damage": ("Осады", "урона"),
    "coins": ("Казна", "монет"),
    "hunt": ("Награды", "HUNT"),
}
PERIODS = {1: "24 ч", 7: "7 дней", 30: "30 дней", 90: "90 дней", 0: "Всё время"}
MISSIONS = {
    "scrap-drive": "Сбор лома",
    "supply-run": "Снабжение",
    "war-chest": "Военная казна",
}


def mission(state):
    row = state.db.execute(
        "SELECT payload FROM contribution_snapshots WHERE clan=? AND kind='mission' ORDER BY at DESC LIMIT 1",
        (state.get("contribution_clan"),),
    ).fetchone()
    current = (json.loads(row[0]).get("mission") or {}) if row else {}
    if not current.get("requiredPoints") or current.get("progressPoints") is None:
        return None
    return dict(
        name=MISSIONS.get(current.get("key"), "Задание клана"),
        points=current["progressPoints"],
        goal=current["requiredPoints"],
        complete=current.get("status") == "completed",
    )


def summary(state, user, days=7, plan=False):
    if plan:
        return dict(
            screen="distribution",
            breakdown=hunt_payouts.render_plan(
                state, data_only=True, clan_name=state.get("clan_name", "")
            ),
        )
    timeline = {}
    data = contributions.report(state, days, data_only=True, timeline=timeline)
    if not data:
        raise MonitorError("Статистика ещё не собрана.")
    handle = user.get("username")
    username = (handle or "").lstrip("@").casefold()
    matches = [
        r
        for r in data["rows"]
        if username and r["name"].lstrip("@").casefold() == username
    ]
    return dict(
        screen="statistics",
        stats=data,
        days=days,
        mission=mission(state),
        member=matches[0] if len(matches) == 1 else None,
        series=[dict(at=at, values=values) for at, values in sorted(timeline.items())],
    )


def chat_page(data, metric, days, url=None):
    from .contribution_rich import name, number

    def button(label, key, period):
        prefix = "✓ " if (key, period) == (metric, days) else ""
        return dict(text=prefix + label, callback_data=f"stats:{key}:{period}")

    back = button("Сводка", "overview", days)
    if data["screen"] == "distribution":
        return hunt_payouts.plan_html(data["breakdown"]), {"inline_keyboard": [[back]]}
    stats = data["stats"]
    rows = stats["rows"]
    title = "Сводка" if metric == "overview" else METRICS[metric][0]
    parts = [
        f"<h2>📊 {escape(stats['clan'])}</h2><p><b>{title}</b> · {PERIODS[days]}</p>"
    ]
    task = data.get("mission")
    if task:
        progress = "Выполнено" if task["complete"] else "Сейчас"
        parts.append(
            f"<blockquote>🎯 {progress} · <b>{escape(task['name'])}</b><br>"
            f"{number(task['points'])} из {number(task['goal'])} очк.</blockquote>"
        )
    me = data.get("member")
    if metric == "overview":
        parts.append(
            "<table bordered striped compact><tr><th>Показатель</th><th>Клан</th>"
            + ("<th>Ваш вклад</th>" if me else "")
            + "</tr>"
        )
        for key, icon in zip(METRICS, ("🎯", "⚔️", "🪙", "💎")):
            label, unit = METRICS[key]
            total = number(sum(row[key] for row in rows))
            parts.append(
                f"<tr><td>{icon} {label}<br><i>{unit}</i></td><td><b>{total}</b></td>"
                + (f"<td>{number(me[key])}</td>" if me else "")
                + "</tr>"
            )
        parts.append("</table>")
    else:
        unit = METRICS[metric][1]
        ranked = sorted((r for r in rows if r[metric]), key=lambda r: -r[metric])
        parts.append(
            f"<p>Всего · <b>{number(sum(r[metric] for r in rows))} {unit}</b></p>"
        )
        if ranked:
            parts.append(
                f"<table bordered striped compact><tr><th>№</th><th>Участник</th><th>{unit}</th></tr>"
            )
            for index, row in enumerate(ranked[:10], 1):
                label = name(row["name"])
                if row is me:
                    label = f"<b>{label}</b>"
                parts.append(
                    f"<tr><td>{index}</td><td>{label}</td><td><b>{number(row[metric])}</b></td></tr>"
                )
            parts.append("</table>")
        else:
            parts.append("<p>За этот период записей пока нет.</p>")
        if me:
            parts.append(f"<p>Ваш вклад · <b>{number(me[metric])} {unit}</b></p>")
    if (
        stats["error"]
        or stats["unresolved"]
        or any(r[3] or r[4] for r in stats["statuses"])
    ):
        parts.append(
            "<p><i>История может быть неполной. Подробности в графиках.</i></p>"
        )
    tabs = [button(title, key, days) for key, (title, _) in METRICS.items()]
    buttons = [tabs[:2], tabs[2:], [button(PERIODS[p], metric, p) for p in (1, 7, 30)]]
    buttons.append([button("Расчёт HUNT за последнее задание", "plan", days)])
    links = [back]
    if url:
        links.append(dict(text="Графики и рейтинг", web_app={"url": url}))
    buttons.append(links)
    return "".join(parts), {"inline_keyboard": buttons}


async def publish(telegram, chat_id, data, metric, days, message_id=None):
    from .service import APIError

    content, buttons = chat_page(data, metric, days, telegram.cfg.get("miniapp_url"))
    payload = dict(chat_id=chat_id)
    if buttons:
        payload["reply_markup"] = buttons
    payload["rich_message"] = dict(html=content, skip_entity_detection=True)
    if message_id:
        try:
            return await telegram.call(
                "editMessageText", dict(payload, message_id=message_id)
            )
        except APIError as exc:
            if exc.code != 400:
                raise
            if "message is not modified" in str(exc).lower():
                return
            # Some older plain-text cards cannot be converted in place.
    return await telegram.call("sendRichMessage", payload)
