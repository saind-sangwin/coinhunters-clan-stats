"""Persisted leadership transitions and compact Telegram notifications."""

from __future__ import annotations

import random
from datetime import datetime, timezone
from html import escape

from .common import MonitorError
from .emojis import FALLBACKS as CLAN_ICONS
from .emojis import emoji_html, read_emojis
from .location_icons import FALLBACKS as LOCATION_ICONS
from .location_icons import location_html, read_location_emojis
from .render import NAMES, active_lands, damage, parse_time

REACTIONS = ("🔥", "⚡", "🎯", "💎", "🚀", "🦊", "🐲", "🍀", "🌟", "🦁")


def recipients(cfg):
    ids = cfg.get("overtake_mention_user_ids", [])
    if (
        not isinstance(ids, list)
        or len(ids) > 100
        or any(type(uid) is not int or uid <= 0 for uid in ids)
    ):
        raise MonitorError(
            "overtake_mention_user_ids must contain at most 100 positive Telegram user IDs."
        )
    return list(dict.fromkeys(ids))


def overtakes(previous, current, cfg):
    if not previous:
        return []
    old_lands = {land["region"]: land for land in active_lands(previous)}
    own_id, own_tag = cfg.get("own_clan_id"), cfg.get("own_clan_tag", "")

    def own(row):
        return row["clan"]["id"] == own_id if own_id else row["clan"]["tag"] == own_tag

    events = []
    for land in active_lands(current):
        old = old_lands.get(land["region"])
        if not old or parse_time(old["siegeStartAt"]) != parse_time(
            land["siegeStartAt"]
        ):
            continue
        before = [r for r in old["standings"] if r.get("ranked", True)]
        after = [r for r in land["standings"] if r.get("ranked", True)]
        ours = next((r for r in before if own(r)), None)
        # A tie is not a unique damage lead; an absent clan is not assumed to have zero damage.
        if (
            not ours
            or ours["damage"] <= 0
            or any(r["damage"] >= ours["damage"] for r in before if not own(r))
        ):
            continue
        now_ours = next(
            (r for r in after if r["clan"]["id"] == ours["clan"]["id"]), None
        )
        if not now_ours or not after:
            continue
        leader = max(after, key=lambda r: (r["damage"], r["clan"]["id"]))
        if leader["damage"] > now_ours["damage"]:
            events.append(
                {
                    "region": land["region"],
                    "clan": leader["clan"],
                    "damage": leader["damage"],
                }
            )
    return events


def render_alert(events, cfg):
    clans = read_emojis() if cfg.get("custom_emojis", True) else {}
    locations = (
        read_location_emojis()
        if cfg.get("custom_emojis", True) and cfg.get("location_emojis", True)
        else {}
    )
    lines = ["🚨 Нас обогнали!"]
    for event in events:
        region, clan = event["region"], event["clan"]
        location = location_html(region, locations) or LOCATION_ICONS.get(region, "📍")
        emblem = (
            emoji_html(clan, clans)
            or CLAN_ICONS.get((clan.get("emblem") or {}).get("shape"), "🛡️") + " "
        )
        prefix = "• " if len(events) > 1 else ""
        lines.append(
            f"{prefix}{location} {escape(NAMES.get(region, region))} — {emblem}<b>[{escape(clan['tag'])}]</b> {damage(event['damage'])}"
        )
    mentions = [
        f'<a href="tg://user?id={uid}">{random.choice(REACTIONS)}</a>'
        for uid in recipients(cfg)
    ]
    if mentions:
        lines.extend(["", " ".join(mentions)])
    return "\n".join(lines)


def observe(state, snapshot, cfg):
    """Persist cursor and outbox together, independently of board/preview snapshots."""
    saved = state.get("overtake_alerts", {"previous": None, "queue": []})
    events = overtakes(saved["previous"], snapshot, cfg)
    if events:
        saved["queue"].append({"events": events, "sending": False})
    saved["previous"] = snapshot
    state.set("overtake_alerts", saved)


async def deliver(state, telegram, game=None, cfg=None):
    saved = state.get("overtake_alerts", {"queue": []})
    while saved["queue"]:
        item = saved["queue"][0]
        if item["sending"]:
            raise MonitorError(
                "Overtake alert send outcome unknown; inspect chat before clearing its queue entry."
            )
        if telegram.chat_id is None:
            await telegram.initialize()
        if game is not None:
            from .members import eligible_members, refresh_roster

            names = await refresh_roster(state, game, cfg, force=True)
            ids = await eligible_members(state, telegram, names)
            item["html"] = render_alert(
                item["events"], {**cfg, "overtake_mention_user_ids": ids}
            )
        elif "html" not in item:
            item["html"] = render_alert(item["events"], cfg or {})
        item["sending"] = True
        state.set("overtake_alerts", saved)
        try:
            payload = {
                "chat_id": telegram.chat_id,
                "text": item["html"],
                "parse_mode": "HTML",
                "disable_notification": False,
                "link_preview_options": {"is_disabled": True},
            }
            # Classic messages expose text_mention entities directly to Telegram clients.
            result = await telegram.call("sendMessage", payload)
        except MonitorError as exc:
            if getattr(exc, "code", 0):
                item["sending"] = False
                state.set("overtake_alerts", saved)
            raise
        saved["queue"].pop(0)
        saved["last_message_id"] = result["message_id"]
        saved["last_delivery"] = {
            "chat_id": telegram.chat_id,
            "message_id": result["message_id"],
            "at": datetime.now(timezone.utc).isoformat(),
        }
        state.set("overtake_alerts", saved)
