from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from zoneinfo import ZoneInfo

from .emojis import emoji_html, read_emojis
from .location_icons import location_html, read_location_emojis
from .location_mosaic import mosaic_html, read_mosaics

NAMES = {
    "survivor-camp": "Место выживших",
    "supply-barn": "Ферма",
    "haystack-field": "Поле со стогами",
    "fuel-depot": "Хранилище топлива",
    "bulldozer-yard": "Стоянка бульдозера",
    "checkpoint-charlie": "Блокпост Чарли",
    "muddy-patch": "Грязное поле",
    "swampy-ground": "Болото",
    "ruined-house": "Разрушенный дом",
    "sos-shelter": "SOS Убежище",
    "wrecked-house": "Разбитая лавка",
    "water-plant": "Очистительный завод",
    "abandoned-checkpoint": "Покинутый пропускной пункт",
    "helipad": "Вертолетная площадка",
    "robbed-truck": "Ограбленный грузовик",
    "west-lighthouse": "Западный маяк",
    "soon-airdrop": "Заброшенная теплица",
    "bay": "Порт",
    "pirates": "Пиратская бухта",
    "cemetery": "Кладбище",
    "mines": "Шахты",
    "radiostation": "Радиовышка",
    "metro-1": "Метро",
    "containers": "Контейнеры",
    "las-vegas": "Лас Вегас",
    "volcano": "Химический завод",
    "titanium-plant": "Титановый завод",
    "nuclear-power-plant": "АЭС",
    "military-plant": "Военный завод",
    "circus": "Цирк",
    "fuel": "Заправка",
    "ufo": "Зона 51",
    "stadion": "Стадион",
    "highway": "Шоссе",
    "bridge": "Мост",
}


def parse_time(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamp without timezone")
    return dt


def damage(value: int) -> str:
    for divisor, suffix in ((10**12, "T"), (10**9, "B"), (10**6, "M"), (10**3, "K")):
        if value >= divisor:
            n = Decimal(value) / divisor
            return (
                format(n.quantize(Decimal(".01")), "f").rstrip("0").rstrip(".") + suffix
            )
    return str(value)


def remaining(end: datetime, now: datetime) -> str:
    seconds = max(0, int((end - now).total_seconds()))
    if seconds <= 0:
        return "итог уточняется"
    minutes = (seconds + 59) // 60
    hours, minutes = divmod(minutes, 60)
    return f"{hours}ч {minutes:02}м" if hours else f"{minutes}м"


def active_lands(snapshot: dict) -> list[dict]:
    return sorted(
        (r for r in snapshot["lands"] if r["state"] == "siege"),
        key=lambda r: (r["siegeEndsAt"], r["region"]),
    )


def free_lands(snapshot: dict) -> list[dict]:
    """Use the game's explicit free state, never infer it from an expired timer."""
    return sorted(
        (r for r in snapshot["lands"] if r["state"] == "free"),
        key=lambda r: (NAMES.get(r["region"], r["region"]), r["region"]),
    )


def board_lands(snapshot: dict) -> list[dict]:
    return active_lands(snapshot) + free_lands(snapshot)


def countdown_html(end: datetime, now: datetime) -> str:
    """Telegram updates the relative date locally, including seconds near expiry."""
    return f'<tg-time unix="{int(end.timestamp())}" format="r">{remaining(end, now)}</tg-time>'


def load_icons(cfg):
    emojis = read_emojis() if cfg.get("custom_emojis", True) else {}
    locations = (
        read_location_emojis()
        if cfg.get("custom_emojis", True) and cfg.get("location_emojis", True)
        else {}
    )
    mosaics = read_mosaics() if locations and cfg.get("location_mosaics", True) else {}
    return emojis, locations, mosaics


def legend_html(cfg):
    lines = [
        "⚔️ - осада, до окончания больше 1 часа.",
        "🚨 - до окончания не больше 1 часа; после истечения времени итог уточняется.",
        "🟢 - свободная локация, можно начать осаду.",
        f"⭐ - наш клан [{escape(str(cfg.get('own_clan_tag', '')))}].",
        "B / M / K / T - млрд / млн / тыс. / трлн урона.",
        "Жирный тег - лидер осады или наш клан.",
        "Порядок строк - осады по ближайшему завершению, затем свободные локации.",
    ]
    return (
        "<blockquote>" + "<br>".join("- " + line for line in lines) + "</blockquote>",
        "<blockquote>" + "\n".join("- " + line for line in lines) + "</blockquote>",
    )


def render(
    snapshot: dict,
    previous: dict | None,
    collected_at: str,
    cfg: dict,
    *,
    error: str | None = None,
    now: datetime | None = None,
    icons=None,
    page=None,
    total=None,
    free_total=None,
    include_legend=True,
) -> tuple[str, str]:
    """Rich and portable HTML for all sieges and free lands, without owned lands."""
    now = now or datetime.now(timezone.utc)
    tz = ZoneInfo(cfg.get("timezone", "UTC"))
    local = now.astimezone(tz)
    offset = local.strftime("%z")
    tz_label = f"UTC{offset[:3]}:{offset[3:]}"
    rows = board_lands(snapshot)
    siege_count = len(active_lands(snapshot)) if total is None else total
    free_count = len(free_lands(snapshot)) if free_total is None else free_total
    emojis, locations, mosaics = icons if icons is not None else load_icons(cfg)
    title = f"⚔️ CoinHunters · осады — {siege_count} · свободные — {free_count}"
    if page:
        title += f" · {page[0]}/{page[1]}"
    rich = [f"<h2>{title}</h2>"]
    plain = [f"<b>{title}</b>"]
    seen = parse_time(collected_at).astimezone(tz).strftime("%d.%m %H:%M:%S")
    subtitle = f"Обновлено {seen} · {tz_label} · опрос 60 с"
    if error:
        subtitle = f"⚠️ ДАННЫЕ УСТАРЕЛИ · последний успех {seen} · {tz_label}"
        rich.append(f"<p><b>{subtitle}</b><br>{escape(error)}</p>")
        plain.extend([f"<b>{subtitle}</b>", escape(error)])
    else:
        rich.append(f"<p>{subtitle}</p>")
        plain.append(subtitle)
    if not siege_count:
        rich.append("<p>Сейчас активных осад нет.</p>")
        plain.append("\nСейчас активных осад нет.")
    if rows:
        rich.append(
            '<table bordered striped compact><tr><th>Локация</th><th align="center">Осталось</th><th>Кланы и урон</th></tr>'
        )
    for land in rows:
        is_free = land["state"] == "free"
        end = None if is_free else parse_time(land["siegeEndsAt"])
        name = escape(NAMES.get(land["region"], land["region"]))
        urgent = (
            "🟢" if is_free else ("🚨" if (end - now).total_seconds() <= 3600 else "⚔️")
        )
        location = location_html(land["region"], locations)
        heading = f"{urgent} {location or name}"
        mosaic = mosaic_html(land["region"], mosaics) if location else ""
        if mosaic:
            heading = f"{urgent}<br>{mosaic}"
        clock = "—" if is_free else countdown_html(end, now)
        ranking = []
        for row in [] if is_free else land["standings"]:
            tag = escape(str(row["clan"]["tag"]))
            own = row["clan"]["tag"] == cfg.get("own_clan_tag", "")
            lead = row.get("rank") == 1 and row.get("ranked", True)
            label = f"{emoji_html(row['clan'], emojis)}[{tag}] {damage(row['damage'])}{' ⭐' if own else ''}"
            if lead or own:
                label = f"<b>{label}</b>"
            ranking.append(label)
        scores = (
            "Свободна"
            if is_free
            else (" · ".join(ranking) if ranking else "Урон пока не опубликован")
        )
        location_cell = '<td align="center">' if mosaic else "<td>"
        rich.append(
            f'<tr>{location_cell}<b>{heading}</b></td><td align="center" valign="middle">{clock}</td><td>{"<br>".join(ranking) if ranking else scores}</td></tr>'
        )
        # The classic fallback keeps names: it has no native table or collapsible key.
        plain.extend(
            [
                "",
                f"<b>{urgent} {location + ' ' if location else ''}{name}</b> — {clock}",
                scores,
            ]
        )
    if rows:
        rich.append("</table>")
    if "land_limits" in snapshot:
        from .land_limits import render_limits

        limits_rich, limits_plain = render_limits(
            snapshot["land_limits"], emojis, now=now, locations=locations
        )
        rich.append(limits_rich)
        plain.extend(["", limits_plain])
    if include_legend:
        rich_legend, plain_legend = legend_html(cfg)
        rich.append(rich_legend)
        plain.extend(["", plain_legend])
    return "\n".join(rich), "\n".join(plain)
