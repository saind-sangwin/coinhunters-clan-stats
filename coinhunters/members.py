"""Match the game roster to Telegram identities observed by this bot."""

import re
import time

from .common import MonitorError
from .shelters import SCHEMA_VERSION, collect_shelters, member_records


def roster_names(roster, cfg):
    if not isinstance(roster, dict) or not isinstance(roster.get("members"), list):
        raise MonitorError("Clan roster schema changed.")
    if (
        roster.get("id") != cfg["own_clan_id"]
        if cfg.get("own_clan_id")
        else roster.get("tag") != cfg.get("own_clan_tag", "")
    ):
        raise MonitorError("Authorized game account belongs to a different clan.")
    names = set()
    for member in roster["members"]:
        user = member.get("user") if isinstance(member, dict) else None
        if not isinstance(user, dict):
            raise MonitorError("Clan member schema changed.")
        name = user.get("name")
        if isinstance(name, str) and re.fullmatch(r"@?[A-Za-z0-9_]{1,32}", name):
            names.add(name.lstrip("@").lower())
    return sorted(names)


async def refresh_roster(state, game, cfg, *, force=False):
    cached = state.get("clan_roster", {})
    shelters = state.get("clan_shelters", {})
    same_clan = (
        cached.get("id") == cfg["own_clan_id"]
        if cfg.get("own_clan_id")
        else cached.get("tag") == cfg.get("own_clan_tag", "")
    )
    ready = (
        cached.get("schema_version") == SCHEMA_VERSION
        and shelters.get("schema_version") == SCHEMA_VERSION
        and shelters.get("clan_id") == cached.get("id")
        and shelters.get("roster_at") == cached.get("at")
        and same_clan
    )
    if not force and ready and time.time() - cached.get("at", 0) < 86400:
        if not shelters["complete"] and time.time() >= shelters["retry_at"]:
            state.set(
                "clan_shelters",
                await collect_shelters(game, cached, shelters, retry_failed=True),
            )
        return cached["names"]
    from .contributions import get

    result = await get(game, "/clan")
    names = roster_names(result, cfg)
    if not isinstance(result.get("id"), str) or not result["id"]:
        raise MonitorError("Clan identity is missing.")
    roster = {
        "schema_version": SCHEMA_VERSION,
        "at": time.time(),
        "names": names,
        "id": result["id"],
        "tag": result["tag"],
        "members": member_records(result),
        "total": len(result["members"]),
    }
    inventory = await collect_shelters(game, roster, shelters)
    # Commit the current roster and its inventory together; departed members
    # are removed, while failed lookups retain explicitly stale last-known data.
    state.set_many({"clan_roster": roster, "clan_shelters": inventory})
    return names


async def eligible_members(state, telegram, names):
    if telegram.chat_id is None:
        await telegram.initialize()
    known = state.get("telegram_known_users", {})
    admins = await telegram.call("getChatAdministrators", {"chat_id": telegram.chat_id})
    for member in admins:
        user = member["user"]
        if not user.get("is_bot"):
            known[str(user["id"])] = user.get("username", "")
    eligible = []
    present_names = set()
    for uid in list(known):
        try:
            member = await telegram.call(
                "getChatMember", {"chat_id": telegram.chat_id, "user_id": int(uid)}
            )
        except MonitorError as exc:
            if getattr(exc, "code", 0) == 400 and any(
                code in str(exc).lower()
                for code in (
                    "user not found",
                    "member not found",
                    "participant_id_invalid",
                    "user_id_invalid",
                )
            ):
                continue
            raise
        username = member["user"].get("username", "").lower()
        known[uid] = username
        present = member["status"] in ("creator", "administrator", "member") or (
            member["status"] == "restricted" and member.get("is_member") is True
        )
        if present and username in names and not member["user"].get("is_bot"):
            eligible.append(int(uid))
            present_names.add(username)
    state.set("telegram_known_users", known)
    state.set(
        "mention_members",
        {
            "at": time.time(),
            "user_ids": eligible,
            "unmatched_names": sorted(set(names) - present_names),
        },
    )
    return eligible
