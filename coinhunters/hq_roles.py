"""Confirmed Telegram identities. Never grant a command from a display name."""

import re
import secrets
import time

from aiohttp import web

LINK = re.compile(r"^/link(?:@(\w+))?(?:\s+(.+))?$", re.I)


def member(roster, uid):
    return next((m for m in roster["members"] if uid and m["userId"] == uid), None)


def by_name(roster, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError()
    found = [
        m
        for m in roster["members"]
        if (m["user"].get("name") or "").strip().lstrip("@").casefold()
        == name.strip().lstrip("@").casefold()
    ]
    if len(found) != 1:
        raise ValueError()
    return found[0]


def role(roster, uid):
    m = member(roster, uid)
    if not m:
        return None
    if uid == roster.get("leaderId"):
        return "Leader"
    return "Officer" if m.get("rank") == "Officer" else "Member"


def identity(state, telegram_id):
    return state.get("hq_links", {}).get(str(telegram_id))


def pending(state, now):
    return {
        k: v
        for k, v in state.get("hq_requests", {}).items()
        if now - 86400 < v["at"] <= now
    }


def request_link(state, roster, user, name, now):
    m = by_name(roster, name)
    tg = str(user["id"])
    links = state.get("hq_links", {})
    if tg in links or m["userId"] in links.values():
        raise ValueError()
    key = secrets.token_hex(8)
    requests = {k: v for k, v in pending(state, now).items() if v["tg"] != tg}
    requests[key] = dict(
        tg=tg,
        player=m["userId"],
        name=m["user"]["name"],
        handle=user.get("username") or "",
        at=now,
    )
    state.set("hq_requests", requests)
    return key


def decide(state, roster, actor, key, approve, now, *, group_owner=False):
    requests = pending(state, now)
    row = requests.get(key)
    if not row or (row["tg"] == str(actor["id"]) and not group_owner):
        raise web.HTTPForbidden()
    if row["player"] == roster.get("leaderId"):
        if not group_owner:
            raise web.HTTPForbidden()
    elif role(roster, identity(state, actor["id"])) != "Leader":
        raise web.HTTPForbidden()
    links = state.get("hq_links", {})
    if approve:
        if (
            row["tg"] in links
            or row["player"] in links.values()
            or by_name(roster, row["name"])["userId"] != row["player"]
        ):
            raise ValueError()
        links[row["tg"]] = row["player"]
    del requests[key]
    state.set_many({"hq_links": links, "hq_requests": requests})


def link_update(update):
    return LINK.fullmatch(
        update.get("message", {}).get("text", "").strip()
    ) or update.get("callback_query", {}).get("data", "").startswith("t:bind:")


async def chat_link(state, tg, game, cfg, update):
    from .contributions import get

    callback = update.get("callback_query")
    msg = callback["message"] if callback else update["message"]
    user = (callback or msg).get("from", {})
    if (
        msg.get("chat", {}).get("id") != tg.chat_id
        or user.get("is_bot")
        or not user.get("id")
        or (not callback and msg.get("sender_chat"))
    ):
        return
    match = LINK.fullmatch(msg.get("text", "").strip())
    if not callback and match[1] and match[1].lower() != str(tg.bot_username).lower():
        return
    out = dict(chat_id=tg.chat_id, reply_parameters={"message_id": msg["message_id"]})
    try:
        roster = await get(game, "/clan")
        if roster["id"] != cfg["own_clan_id"]:
            raise ValueError()
        if callback:
            _, _, key, action = callback["data"].split(":")
            if action not in ("ok", "no"):
                raise ValueError()
            row = pending(state, time.time()).get(key)
            group_owner = False
            if row and row["player"] == roster.get("leaderId"):
                membership = await tg.call(
                    "getChatMember", dict(chat_id=tg.chat_id, user_id=user["id"])
                )
                group_owner = membership.get("status") == "creator"
            decide(
                state,
                roster,
                user,
                key,
                action == "ok",
                time.time(),
                group_owner=group_owner,
            )
            await tg.call(
                "answerCallbackQuery",
                dict(callback_query_id=callback["id"], text="Решение сохранено"),
            )
            await tg.call(
                "editMessageText",
                dict(
                    chat_id=tg.chat_id,
                    message_id=msg["message_id"],
                    text="Привязка подтверждена."
                    if action == "ok"
                    else "Заявка отклонена.",
                ),
            )
            return
        key = request_link(state, roster, user, match[2], time.time())
        out.update(
            text="Привязка к игре · "
            + pending(state, time.time())[key]["name"]
            + "\nПроверьте автора исходного сообщения. Подтверждает глава, для главы — владелец группы.",
            reply_markup={
                "inline_keyboard": [
                    [
                        dict(text=title, callback_data="t:bind:" + key + ":" + action)
                        for title, action in [
                            ("Подтвердить", "ok"),
                            ("Отклонить", "no"),
                        ]
                    ]
                ]
            },
        )
    except (ValueError, KeyError, web.HTTPForbidden):
        if callback:
            await tg.call(
                "answerCallbackQuery",
                dict(
                    callback_query_id=callback["id"],
                    text="Недостаточно прав или заявка устарела.",
                ),
            )
            return
        out["text"] = (
            "Отправьте /link игровой_ник. Нужен уникальный участник без действующей привязки."
        )
    await tg.call("sendMessage", out)
