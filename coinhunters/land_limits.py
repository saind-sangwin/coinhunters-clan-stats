"""Current landowners ordered by game reputation."""

import re
from datetime import datetime, timezone
from html import escape

import httpx

from .common import GAME_API, MonitorError, load_auth
from .emojis import emoji_html
from .location_icons import FALLBACKS, location_html

HEADERS = ("Место в топе", "Кланы", "Лимиты", "До освобождения")
UNAVAILABLE = "Лимиты владельцев земель временно недоступны."
EMPTY = "Сейчас нет кланов, владеющих землями."


def owned_lands(snapshot):
    owners = {}
    for land in snapshot["lands"]:
        if land["state"] != "owned":
            continue
        owner = land.get("owner")
        if (
            not isinstance(owner, dict)
            or not isinstance(owner.get("id"), str)
            or not owner["id"]
        ):
            raise MonitorError("Invalid land owner data.")
        owners.setdefault(owner["id"], []).append(land)
    return owners


def build_limits(snapshot, result):
    owners = owned_lands(snapshot)
    items = result.get("items") if isinstance(result, dict) else None
    if not isinstance(items, list):
        raise MonitorError("Invalid ranked clan list.")
    rows, seen = [], set()
    for rank, clan in enumerate(items, 1):
        if (
            not isinstance(clan, dict)
            or not isinstance(clan.get("id"), str)
            or not clan["id"]
            or clan["id"] in seen
            or not isinstance(clan.get("tag"), str)
            or type(clan.get("level")) is not int
            or clan["level"] < 0
        ):
            raise MonitorError("Invalid ranked clan data.")
        seen.add(clan["id"])
        owned = owners.get(clan["id"], [])
        if not owned:
            continue
        icons = "".join(FALLBACKS.get(land["region"], "📍") for land in owned)
        value = f"{len(owned)}/{clan['level'] + 1}"
        if icons:
            value += f" ({icons})"
        deadlines = []
        for land in owned:
            try:
                end = datetime.fromisoformat(
                    land["controlUntil"].replace("Z", "+00:00")
                )
                if end.tzinfo is None:
                    raise ValueError("Missing timezone")
                deadlines.append((end, land["region"]))
            except (KeyError, AttributeError, TypeError, ValueError):
                pass
        nearest = (
            min(end for end, _ in deadlines)
            if deadlines and len(deadlines) == len(owned)
            else None
        )
        release_at = nearest.isoformat() if nearest else None
        release_icons = "".join(
            FALLBACKS.get(region, "📍") for end, region in deadlines if end == nearest
        )
        rows.append(
            {
                "rank": rank,
                "clan": clan,
                "value": value,
                "owned_count": len(owned),
                "release_at": release_at,
                "release_icons": release_icons,
                "owned_regions": [land["region"] for land in owned],
                "release_regions": [
                    region for end, region in deadlines if end == nearest
                ],
            }
        )
    if owners.keys() - seen:
        raise MonitorError("Landowner missing from clan ranking.")
    return {"rows": rows}


async def fetch_limits(game, snapshot):
    try:
        owners = owned_lands(snapshot)
        if not owners:
            return {"rows": []}
        headers = {
            "Telegram-Data": load_auth(),
            "Telegram-Bot": "GAME",
            "Accept": "application/json",
        }
        items, seen = [], set()
        while True:
            response = await game.http.get(
                GAME_API + "/clans",
                params={"start": len(items), "limit": 10, "sort": "reputation"},
                headers=headers,
            )
            body = response.json()
            if (
                response.status_code != 200
                or not isinstance(body, dict)
                or body.get("ok") is not True
            ):
                raise MonitorError("Clan ranking unavailable.")
            result = body.get("result")
            page = result.get("items") if isinstance(result, dict) else None
            if not isinstance(page, list) or (not page and result.get("hasMore")):
                raise MonitorError("Invalid clan ranking page.")
            for clan in page:
                clan_id = clan.get("id") if isinstance(clan, dict) else None
                if not isinstance(clan_id, str) or not clan_id or clan_id in seen:
                    raise MonitorError("Invalid or repeated clan ranking page.")
                seen.add(clan_id)
            items.extend(page)
            if owners.keys() <= seen or not result.get("hasMore"):
                return build_limits(snapshot, {"items": items})
    except (httpx.HTTPError, ValueError, MonitorError):
        # Keep updating attacks, but never present an old ranking as current.
        return {"rows": [], "error": True}


def display_row(row, locations, *, audit=False):
    def icons(regions):
        return "".join(
            location_html(region, locations) or FALLBACKS.get(region, "📍")
            for region in regions
        )

    result = dict(row)
    if "owned_regions" in row:
        result["value"] = (
            row["value"].split(" (", 1)[0] + " (" + icons(row["owned_regions"]) + ")"
        )
    if "release_regions" in row:
        result["release_icons"] = icons(row["release_regions"])
    if audit:
        for key in ("value", "release_icons"):
            result[key] = re.sub(
                r'<tg-emoji emoji-id="([0-9]+)">.*?</tg-emoji>',
                lambda match: f"⟦emoji:{match[1]}⟧",
                result.get(key, ""),
            )
    return result


def release_cell(row, now):
    from .render import countdown_html, parse_time, remaining

    if not row.get("owned_count"):
        return "—", "—"
    if not row.get("release_at"):
        return "Нет данных", "Нет данных"
    end = parse_time(row["release_at"])
    prefix = row.get("release_icons", "")
    prefix = prefix + " " if prefix else ""
    if end <= now:
        return prefix + "Ожидается освобождение", prefix + "Ожидается освобождение"
    return prefix + countdown_html(end, now), prefix + remaining(end, now)


def render_limits(data, emojis, *, now=None, locations=None):
    now = now or datetime.now(timezone.utc)
    if data.get("error"):
        return f"<p>{UNAVAILABLE}</p>", UNAVAILABLE
    if not data["rows"]:
        return f"<p>{EMPTY}</p>", EMPTY
    rich = [
        "<h3>Земли кланов · владельцы</h3>",
        "<table bordered striped compact><tr>"
        + "".join(f"<th>{header}</th>" for header in HEADERS)
        + "</tr>",
    ]
    plain = ["<b>Земли кланов · владельцы</b>", " | ".join(HEADERS)]
    for row in data["rows"]:
        row = display_row(row, locations or {})
        clan = row["clan"]
        label = f"{emoji_html(clan, emojis)}[{escape(clan['tag'])}]"
        timer, timer_plain = release_cell(row, now)
        values = (str(row["rank"]), label, row["value"], timer)
        rich.append("<tr>" + "".join(f"<td>{value}</td>" for value in values) + "</tr>")
        plain.append(" | ".join((str(row["rank"]), label, row["value"], timer_plain)))
    rich.append("</table>")
    return "\n".join(rich), "\n".join(plain)
