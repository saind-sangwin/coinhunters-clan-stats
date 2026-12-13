"""Two stable messages with a balanced, whole-location emoji-budget split."""

import hashlib
import re
from datetime import datetime, timezone

from .common import MonitorError
from .emojis import clan_emoji
from .render import (
    active_lands,
    board_lands,
    free_lands,
    legend_html,
    load_icons,
    render,
)

EMOJI_LIMIT = 100
PLACEHOLDER = "Вся информация о локациях вмещается в сообщение выше… ☝️"


def split_index(costs, limit=EMOJI_LIMIT, first_extra=0):
    total = sum(costs)
    if total + first_extra <= limit:
        return len(costs)
    candidates = []
    left = 0
    for index, cost in enumerate(costs[:-1], 1):
        left += cost
        if left + first_extra <= limit and total - left <= limit:
            candidates.append(
                (abs(2 * index - len(costs)), abs(2 * left - total), -index, index)
            )
    if not candidates:
        raise MonitorError(
            "Locations exceed two-message emoji capacity; no rows were discarded."
        )
    return min(candidates)[-1]


def compose_messages(snapshot, previous, collected_at, cfg, *, error=None, now=None):
    now = now or datetime.now(timezone.utc)
    rows = board_lands(snapshot)
    icons = load_icons(cfg)
    clans, locations, mosaics = icons
    costs = [
        (4 if row["region"] in mosaics else 1) * (row["region"] in locations)
        + (
            sum(bool(clan_emoji(score["clan"], clans)) for score in row["standings"])
            if row["state"] == "siege"
            else 0
        )
        for row in rows
    ]
    extra = sum(
        bool(clan_emoji(row["clan"], clans))
        + sum(region in locations for region in row.get("owned_regions", []))
        + sum(
            region in locations
            for region in row.get("release_regions", [])
            if row.get("release_at")
        )
        for row in snapshot.get("land_limits", {}).get("rows", [])
    )
    boundary = split_index(costs, first_extra=extra)
    divided = boundary < len(rows)
    result = []
    for slot, selected in enumerate((rows[:boundary], rows[boundary:]), 1):
        part_snapshot = {"lands": selected}
        if slot == 1 and "land_limits" in snapshot:
            part_snapshot["land_limits"] = snapshot["land_limits"]
        placeholder = slot == 2 and not divided
        if placeholder:
            rich_legend, plain_legend = legend_html(cfg)
            rich = f"<p><i>{PLACEHOLDER}</i></p>\n{rich_legend}"
            plain = f"<i>{PLACEHOLDER}</i>\n\n{plain_legend}"
        else:
            rich, plain = render(
                part_snapshot,
                previous,
                collected_at,
                cfg,
                error=error,
                now=now,
                icons=icons,
                page=(slot, 2) if divided else None,
                total=len(active_lands(snapshot)),
                free_total=len(free_lands(snapshot)),
                include_legend=slot == 2,
            )
        count = len(re.findall(r'<tg-emoji emoji-id="[0-9]+"', rich))
        if count > EMOJI_LIMIT:
            raise MonitorError("Emoji budget calculation differs from rendered output.")
        result.append(
            {
                "rich": rich,
                "plain": plain,
                "snapshot": part_snapshot,
                "placeholder": placeholder,
                "emoji_count": count,
                "collected_at": collected_at,
                "rendered_at": now.isoformat(),
                "stale": bool(error),
            }
        )
    return result


async def publish_messages(primary, secondary, parts):
    """Record each acknowledged part separately; a partial failure is not atomic success."""
    if len(parts) != 2 or any(part["emoji_count"] > EMOJI_LIMIT for part in parts):
        raise MonitorError("Invalid two-message board plan.")
    ids = []
    for slot, (client, part) in enumerate(zip((primary, secondary), parts), 1):
        if slot == 2:
            client.cfg = client.cfg | {"board_reply_to_message_id": ids[0]}
        mid = await client.publish(
            part["rich"], part["plain"], show_keyboard=not part["placeholder"]
        )
        client.state.set(
            "published_part",
            {key: value for key, value in part.items() if key not in ("rich", "plain")}
            | {
                "message_id": mid,
                "content_hash": hashlib.sha256(
                    part["rich"].encode("utf-8")
                ).hexdigest(),
            },
        )
        ids.append(mid)
    return ids
