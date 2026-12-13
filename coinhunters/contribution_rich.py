"""Narrow native Rich tables; no composite score or inferred activity."""

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

LIMIT = 11000


def number(value):
    return (f"{value:,}" if isinstance(value, int) else f"{value:,.10g}").replace(
        ",", " "
    )


def name(value):
    # Break long handles without dropping identity or allowing game text as HTML.
    value = str(value)
    return "<br>".join(escape(value[i : i + 16]) for i in range(0, len(value), 16))


def render(data, cfg):
    if not data:
        return [
            "<h2>📊 Вклад клана</h2><p>История ещё собирается. "
            "Повторите <code>/clanstats</code> через несколько минут.</p>"
        ]
    rows, days = data["rows"], data["days"]
    period = f"Последние {days} сут." if days else "Вся собранная история"
    zone = ZoneInfo(cfg.get("timezone", "UTC"))
    date = lambda at: datetime.fromtimestamp(at, zone).strftime("%d.%m.%Y %H:%M")
    total = lambda key: sum(r[key] for r in rows)
    active = sum(
        any(
            r[k]
            for k in ("coins", "missions", "mission_coins", "items", "xp", "damage")
        )
        for r in rows
    )
    heading = f"<h2>📊 Вклад клана</h2><p><b>{escape(data['clan'])}</b><br>{period}</p>"
    summary = heading + (
        f"<p><b>{active}</b> участников с зафиксированным вкладом из <b>{len(rows)}</b> в отчёте</p>"
        "<table bordered striped compact><tr><th>За период</th><th>Всего</th></tr>"
        f"<tr><td>🪙 Казна</td><td><b>{number(total('coins'))}</b> монет</td></tr>"
        f"<tr><td>✨ Опыт клана</td><td><b>{number(total('xp'))}</b> XP</td></tr>"
        f"<tr><td>⚔️ Урон в осадах</td><td><b>{number(total('damage'))}</b></td></tr>"
        f"<tr><td>🎯 Миссии</td><td><b>{number(total('missions'))}</b> очк.</td></tr>"
        f"<tr><td>💎 Выплачено</td><td><b>{number(total('hunt'))}</b> HUNT</td></tr></table>"
    )
    leaders = []
    for key, label in [("coins", "Казна"), ("xp", "Опыт"), ("damage", "Урон")]:
        maximum = max((r[key] for r in rows), default=0)
        if maximum > 0:
            tied = [r for r in rows if r[key] == maximum]
            names = ", ".join(escape(r["name"]) for r in tied[:3])
            if len(tied) > 3:
                names += f" и ещё {len(tied) - 3}"
            leaders.append(f"<b>{label}:</b> {names} · {number(maximum)}")
    if leaders:
        summary += (
            "<h3>🏅 Лидеры по направлениям</h3><p>" + "<br>".join(leaders) + "</p>"
        )
    summary += "<blockquote>Показаны сохранённые события. История до начала сбора неполная.</blockquote>"
    pages = [summary]

    def table(title, columns, values, cells, note):
        if not values:
            return
        prefix = f"<h3>{title}</h3><p>{period}</p><table bordered striped compact><tr>"
        prefix += "".join(f"<th>{c}</th>" for c in columns) + "</tr>"
        suffix = "</table><p><i>" + note + "</i></p>"
        body = ""
        for row in values:
            line = "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells(row)) + "</tr>"
            if body and len((prefix + body + line + suffix).encode("utf-8")) > LIMIT:
                pages.append(prefix + body + suffix)
                body = ""
            body += line
        pages.append(prefix + body + suffix)

    ordered = lambda keys: sorted(
        (r for r in rows if any(r[k] for k in keys)),
        key=lambda r: tuple(-r[k] for k in keys) + (r["name"].casefold(),),
    )
    table(
        "🪙 Казна и развитие",
        ["Участник", "Монеты", "XP"],
        ordered(("coins", "xp")),
        lambda r: [
            name(r["name"]),
            "<b>" + number(r["coins"]) + "</b>",
            number(r["xp"]),
        ],
        "По взносам в казну, затем по XP. Опыт от клановых выплат здесь не учитывается.",
    )
    table(
        "⚔️ Завершённые осады",
        ["Участник", "Урон", "Участие"],
        ordered(("damage", "hits")),
        lambda r: [
            name(r["name"]),
            "<b>" + number(r["damage"]) + "</b>",
            f"{r['sieges']} осад<br>{r['hits']} ударов",
        ],
        "По урону. Осада относится к дате окончания; показан последний наблюдавшийся итог.",
    )
    table(
        "🎯 Клановые миссии",
        ["Участник", "Очки", "Вложено"],
        ordered(("missions", "mission_coins", "items")),
        lambda r: [
            name(r["name"]),
            "<b>" + number(r["missions"]) + "</b>",
            f"{number(r['mission_coins'])} монет<br>{number(r['items'])} предм.",
        ],
        "Вложения в миссии показаны отдельно от прямых взносов в казну.",
    )
    table(
        "💎 Выплаты участникам",
        ["Участник", "HUNT", "XP от выплат"],
        ordered(("hunt", "internal_xp")),
        lambda r: [
            name(r["name"]),
            "<b>" + number(r["hunt"]) + "</b>",
            number(r["internal_xp"]),
        ],
        "Полученные награды, не дополнительный вклад. XP от выплат отделён от заработанного XP.",
    )
    silent = [
        r
        for r in rows
        if not any(
            r[k]
            for k in (
                "coins",
                "xp",
                "damage",
                "hits",
                "missions",
                "mission_coins",
                "items",
                "hunt",
                "internal_xp",
            )
        )
    ]
    table(
        "🌱 Пока без записей за период",
        ["Участник"],
        sorted(silent, key=lambda r: r["name"].casefold()),
        lambda r: [name(r["name"])],
        "Отсутствие записей не доказывает бездействие: часть истории могла не попасть в сбор.",
    )
    labels = {
        "roster": "Состав",
        "ledger": "Журнал",
        "mission": "Миссии",
        "sieges": "Осады",
    }
    health = []
    for source, first, last, error, gaps in data["statuses"]:
        stale = not last or data["now"] - last > (900 if source == "sieges" else 300)
        health.append(
            f"{'⚠️' if error or gaps or stale else '✓'} <b>{labels.get(source, escape(source))}</b> · "
            + (date(last) if last else "ещё не обновлён")
            + (f"<br>Сбор с {date(first)}" if first else "")
            + (f"<br>{escape(error)}" if error else "")
            + (f"<br>Возможных пропусков: {gaps}" if gaps else "")
            + ("<br>Данные требуют обновления" if stale else "")
        )
    notes = "<h3>ℹ️ О данных</h3><p>" + "</p><p>".join(health) + "</p>"
    if data["error"]:
        notes += "<blockquote>" + escape(data["error"]) + "</blockquote>"
    notes += (
        f"<p>Часовой пояс: {escape(str(zone))}.<br>"
        f"Не удалось однозначно определить участника: <b>{data['unresolved']}</b> событий.<br>"
        "Имена сопоставлены с составом; переименования могут влиять на точность. "
        "Общего балла нет: разные виды вклада не складываются.</p>"
        "<h3>Другой период</h3><p><code>/clanstats 1</code> · сутки<br>"
        "<code>/clanstats 7</code> · неделя<br><code>/clanstats 30</code> · 30 дней<br>"
        "<code>/clanstats all</code> · вся история</p>"
    )
    pages.append(notes)
    # Pack complete sections together without cutting a table or flooding the chat.
    packed = []
    for page in pages:
        if packed and len((packed[-1] + page).encode("utf-8")) <= LIMIT:
            packed[-1] += page
        else:
            packed.append(page)
    return packed
