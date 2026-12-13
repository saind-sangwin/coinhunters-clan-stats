"""Persistent attack planning. This module never sends game attacks."""

import logging
import re
import secrets
import time
from datetime import datetime, timezone
from html import escape

from . import hq_ops, hq_roles, siege_routes
from .common import MonitorError
from .emojis import emoji_html, read_emojis
from .location_icons import location_html, read_location_emojis
from .location_mosaic import read_mosaics
from .members import refresh_roster
from .render import NAMES, countdown_html, damage, parse_time
from .shelters import condo_level

AMMO = {"bomb": ("💣", 200_000_000), "dynamite": ("🧨", 2_000_000_000)}
COMMAND = re.compile(r"^/target(?:@([A-Za-z0-9_]+))?(?:\s|$)", re.I)
MAX_COUNT = 1_000_000
LOG = logging.getLogger("coinhunters")


def missing_message(exc, description):
    # Only an explicit Telegram rejection proves the message is unavailable.
    return getattr(exc, "code", 0) == 400 and description in str(exc).lower()


def pending_updates(state, updates, chat_id):
    pending = {u["update_id"]: u for u in state.get("target_updates", [])}
    for update in updates:
        message = update.get("message", {})
        callback = update.get("callback_query", {})
        if (
            message.get("chat", {}).get("id") == chat_id
            and (
                hq_roles.link_update(update)
                or COMMAND.match(message.get("text", ""))
                or siege_routes.COMMAND.match(message.get("text", ""))
            )
        ) or (
            callback.get("message", {}).get("chat", {}).get("id") == chat_id
            and callback.get("data", "").startswith("t:")
        ):
            pending[update["update_id"]] = update
    return sorted(pending.values(), key=lambda u: u["update_id"])


def command_region(message):
    """Resolve custom emoji IDs, never their ambiguous fallback glyphs."""
    match = COMMAND.match(message.get("text", ""))
    if not match:
        return None
    if not any(e.get("type") == "custom_emoji" for e in message.get("entities", [])):

        def normalize(name):
            return " ".join(name.casefold().replace("ё", "е").replace("-", " ").split())

        argument = message["text"][match.end() :].strip().casefold()
        if argument in NAMES:
            return argument
        labels = {normalize(label): k for k, label in NAMES.items()}
        labels.update({"радио вышка": "radiostation", "сос убежище": "sos-shelter"})
        return labels.get(normalize(argument))
    mapping = {str(v["custom_emoji_id"]): k for k, v in read_location_emojis().items()}
    for region, tiles in read_mosaics().items():
        mapping.update({str(t["custom_emoji_id"]): region for t in tiles})
    raw = message["text"].encode("utf-16-le")
    command_end = len(message["text"][: match.end()].encode("utf-16-le")) // 2
    regions, spans = set(), []
    for entity in message.get("entities", []):
        if (
            entity.get("type") != "custom_emoji"
            or entity.get("offset", -1) < command_end
        ):
            continue
        region = mapping.get(str(entity.get("custom_emoji_id")))
        if not region:
            return None
        regions.add(region)
        spans.append((entity["offset"] * 2, (entity["offset"] + entity["length"]) * 2))
    for start, end in sorted(spans, reverse=True):
        raw = raw[:start] + raw[end:]
    remainder = raw.decode("utf-16-le")[match.end() :].strip()
    return next(iter(regions)) if len(regions) == 1 and not remainder else None


def shelter_base(inventory, region):
    if not inventory or not inventory.get("complete"):
        raise MonitorError(
            "Не удалось получить все убежища клана. Повторите /target позже."
        )
    ids = {}
    for member in inventory["members"].values():
        if member.get("status") != "ok":
            raise MonitorError("Данные убежищ неполные. Повторите /target позже.")
        for shelter in member["shelters"]:
            if shelter["region"] == region:
                ids[shelter["id"]] = condo_level(shelter)
    return sum(ids.values()) * 1_000_000_000


def shelter_members(inventory, region):
    shelter_base(
        inventory, region
    )  # Require a complete inventory before assigning shares.
    return {
        uid: {
            "name": member.get("name", ""),
            "shelter_shares": {
                s["id"]: condo_level(s)
                for s in member["shelters"]
                if s["region"] == region
            },
            "shelter_ids": sorted(
                {s["id"] for s in member["shelters"] if s["region"] == region}
            ),
        }
        for uid, member in inventory["members"].items()
    }


def ensure_shelter_members(target, state):
    if "shelter_members" not in target:
        inventory = state.get("clan_shelters")
        target["shelter_members"] = shelter_members(inventory, target["region"])
        target["base"] = shelter_base(inventory, target["region"])


def planned_damage(target):
    votes = target.get("attendance", {})
    excluded = {v["member_id"] for v in votes.values() if not v["attending"]}
    members = target.get("shelter_members")
    base = (
        target["base"]
        if members is None
        else sum(
            {
                sid: member.get("shelter_shares", {}).get(sid, 1)
                for uid, member in members.items()
                if uid not in excluded
                for sid in member["shelter_ids"]
            }.values()
        )
        * 1_000_000_000
    )
    ammo = sum(
        counts.get(kind, 0) * value
        for uid, counts in target["contributions"].items()
        if votes.get(uid, {}).get("attending", True)
        for kind, (_, value) in AMMO.items()
    )
    return base, ammo


def attendance_member(target, user, state=None):
    links = state.get("hq_links", {}) if state is not None else {}
    linked = links.get(str(user["id"]))
    if linked:
        return linked if linked in target["shelter_members"] else None
    votes = target.get("attendance", {})
    previous = votes.get(str(user["id"]))
    members = target["shelter_members"]
    if (
        previous
        and previous["member_id"] in members
        and previous["member_id"] not in links.values()
    ):
        return previous["member_id"]
    username = user.get("username", "").lstrip("@").lower()
    matches = [
        uid
        for uid, m in members.items()
        if username and str(m.get("name") or "").lstrip("@").lower() == username
    ]
    if len(matches) != 1 or matches[0] in links.values():
        return None
    if any(
        uid != str(user["id"]) and vote["member_id"] == matches[0]
        for uid, vote in votes.items()
    ):
        return None
    return matches[0]


def own(standing, cfg):
    clan = standing["clan"]
    return (
        clan["id"] == cfg["own_clan_id"]
        if cfg.get("own_clan_id")
        else clan["tag"] == cfg.get("own_clan_tag", "")
    )


def button(data, label, style=None):
    color = f' style="{style}"' if style else ""
    return f'<tg-button type="callback_data" data="{data}"{color}>{label}</tg-button>'


def render_target(target, cfg):
    land = target["land"]
    standings = land.get("standings", []) if land["state"] == "siege" else []
    current = sum(s["damage"] for s in standings if own(s, cfg))
    base, extra = planned_damage(target)
    location = location_html(target["region"], read_location_emojis())
    parts = [
        f"<h2>🎯 Цель атаки · {location} {escape(NAMES.get(target['region'], target['region']))}</h2>"
    ]
    if target.get("proposal") and not target.get("order_label"):
        parts.append(
            "<p>Предложение участника · приоритет назначает руководство в Штабе.</p>"
        )
    if target.get("order_label"):
        parts.append("<p><b>" + escape(target["order_label"]) + "</b></p>")
    status = "Свободна" if land["state"] == "free" else "Осада"
    if target.get("closed"):
        status = "Цель закрыта: осада завершилась или сменилась"
    elif land["state"] == "siege":
        status += " · " + countdown_html(
            parse_time(land["siegeEndsAt"]), datetime.now(timezone.utc)
        )
    parts.append(f"<p>Данные осады: {escape(target['observed_at'])}</p>")
    parts.append(
        "<table bordered striped compact><tr><th>Показатель</th><th>Значение</th></tr>"
        f"<tr><td>Состояние</td><td>{status}</td></tr>"
        f"<tr><td>Текущий урон клана</td><td><b>{damage(current)}</b></td></tr>"
        f"<tr><td>Потенциал урона клана*</td><td><b>{damage(base + extra)}</b>"
        f"<br>• Убежища: {damage(base)}"
        f"<br>• Боезапас: {damage(extra)}</td></tr></table>"
    )
    parts.append(
        "<p><i>* Потенциал — общий план, без вычета уже использованных ударов."
        " Учитываются убежища и боезапас тех, кто успевает. По умолчанию — все.</i></p>"
    )
    parts.append(siege_routes.target_html(target.get("routes"), target["region"]))
    parts.append("<h3>Противники</h3>")
    icons = read_emojis()
    opponents = []
    for row in standings:
        if own(row, cfg):
            continue
        label = f"{emoji_html(row['clan'], icons)}[{escape(row['clan']['tag'])}] {damage(row['damage'])}"
        if row.get("rank") == 1 and row.get("ranked", True):
            label = f"<b>{label}</b>"
        opponents.append(label)
    parts.append("<p>" + ("<br>".join(opponents) or "Пока нет") + "</p>")
    if not target.get("closed"):
        parts.append(
            "<tg-button-row>"
            + button(f"t:a:{target['id']}:yes", "Успею", "success")
            + button(f"t:a:{target['id']}:no", "Не успею", "danger")
            + "</tg-button-row>"
        )
        parts.append(
            "<tg-button-row>"
            + "".join(
                button(
                    f"t:o:{target['id']}:{kind}", f"У меня есть {icon} +{damage(value)}"
                )
                for kind, (icon, value) in AMMO.items()
            )
            + "</tg-button-row>"
        )
    return "".join(parts)


def render_counter(session, token):
    icon, value = AMMO[session["kind"]]
    n = session["count"]
    prefix = f"t:s:{token}:{session['revision']}:"
    return (
        f"<h3>{icon} Количество: {n}</h3><p>Ваш вклад: {damage(n * value)}</p>"
        "<tg-button-row>"
        + button(prefix + "minus", "-1")
        + button(prefix + "plus", "+1")
        + "</tg-button-row><tg-button-row>"
        + button(prefix + "save", "Подтвердить", "success")
        + "</tg-button-row>"
    )


async def edit_target(telegram, target, cfg):
    if not target.get("message_id") or target.get("message_unavailable"):
        return
    try:
        await telegram.call(
            "editMessageText",
            {
                "chat_id": telegram.chat_id,
                "message_id": target["message_id"],
                "rich_message": {
                    "html": render_target(target, cfg),
                    "skip_entity_detection": True,
                },
            },
        )
    except MonitorError as exc:
        if missing_message(exc, "message to edit not found"):
            # Retain the ID and contributions for audit; do not recreate a deleted card.
            target.update(
                message_unavailable=True,
                closed=True,
                dirty=False,
                message_unavailable_at=datetime.now(timezone.utc).isoformat(),
            )
            LOG.warning(
                "target_message_unavailable message_id=%s", target["message_id"]
            )
        elif "message is not modified" not in str(exc):
            raise


def observe_target(target, snapshot):
    land = next((l for l in snapshot["lands"] if l["region"] == target["region"]), None)
    if land is None:
        raise MonitorError("Локация отсутствует в ответе игры.")
    start = land.get("siegeStartAt") if land["state"] == "siege" else None
    if land["state"] == "owned" or (
        target.get("siege_start") and target["siege_start"] != start
    ):
        target["closed"] = True
    if not target.get("closed"):
        target["siege_start"] = start
        target["land"] = land
    target["observed_at"] = datetime.now(timezone.utc).strftime("%d.%m %H:%M:%S UTC")
    target["dirty"] = True


async def refresh_targets(state, telegram, snapshot, cfg, game=None):
    targets = state.get("attack_targets", {})
    report = None
    if game is not None and any(not t.get("closed") for t in targets.values()):
        try:
            data = await siege_routes.collect(state, game, cfg, snapshot["lands"])
            report = siege_routes.calculate(data)
        except MonitorError:
            LOG.warning("siege_routes_refresh_unavailable")
    for target in targets.values():
        if target.get("message_unavailable"):
            continue
        if target.get("closed") and not target.get("dirty"):
            continue
        if not target.get("closed") and state.get("clan_shelters", {}).get("complete"):
            inventory = state.get("clan_shelters")
            target["shelter_members"] = shelter_members(inventory, target["region"])
            target["base"] = shelter_base(inventory, target["region"])
        ensure_shelter_members(target, state)
        target["routes"] = report
        observe_target(target, snapshot)
        order = (
            state.get("hq_orders_v1", {}).get("orders", {}).get(target["region"], {})
        )
        target["order_label"] = ""
        if order.get("expires", 0) > time.time() and (
            not order.get("start") or order["start"] == target.get("siege_start")
        ):
            target["order_label"] = (
                (
                    "⛔ Не атакуем"
                    if order["priority"] == -1
                    else "Приоритет " + str(order["priority"])
                )
                + " "
                + order.get("text", "")
            )
        target["dirty"] = True
        state.set("attack_targets", targets)
        await edit_target(telegram, target, cfg)
        target["dirty"] = False
        state.set("attack_targets", targets)


async def create_target(state, telegram, game, cfg, update):
    message = update["message"]
    match = COMMAND.match(message["text"])
    if match.group(1) and match.group(1).lower() != str(telegram.bot_username).lower():
        return
    region = command_region(message)
    if not region:
        await telegram.call(
            "sendMessage",
            {
                "chat_id": telegram.chat_id,
                "text": "Используйте /target с названием, кодом или эмодзи локации.",
                "reply_parameters": {"message_id": message["message_id"]},
            },
        )
        return
    tid = str(update["update_id"])
    targets = state.get("attack_targets", {})
    if tid in targets:  # A timed-out send is deliberately never repeated automatically.
        return
    snapshot = await game.snapshot()
    land = next((l for l in snapshot["lands"] if l["region"] == region), None)
    if not land or land["state"] == "owned":
        await telegram.call(
            "sendMessage",
            {
                "chat_id": telegram.chat_id,
                "text": "Локация занята или недоступна для осады.",
                "reply_parameters": {"message_id": message["message_id"]},
            },
        )
        return
    await refresh_roster(state, game, cfg, force=True)
    target = {
        "id": tid,
        "region": region,
        "base": shelter_base(state.get("clan_shelters"), region),
        "contributions": {},
        "land": land,
        "message_id": None,
        "send_pending": True,
    }
    ensure_shelter_members(target, state)
    try:
        data = await siege_routes.collect(
            state, game, cfg, snapshot["lands"], force=True
        )
        target["routes"] = siege_routes.calculate(data)
    except MonitorError:
        target["routes"] = None
    observe_target(target, snapshot)
    # Proposals never create a priority by implication.
    target["proposal"] = True
    if cfg.get("own_clan_id") and hasattr(state, "db"):
        from .headquarters import latest, save_order

        roster = latest(state.db, cfg["own_clan_id"], "roster")
        if roster:
            user = message.get("from", {})
            uid = hq_roles.identity(state, user.get("id"))
            if hq_roles.role(roster, uid) in ("Leader", "Officer"):
                from .contributions import get

                fresh = await get(game, "/clan")
                if fresh.get("id") == roster["id"] and hq_roles.role(fresh, uid) in (
                    "Leader",
                    "Officer",
                ):
                    existing = (
                        state.get("hq_orders_v1", {}).get("orders", {}).get(region, {})
                    )
                    if existing.get("expires", 0) <= time.time():
                        save_order(
                            state,
                            fresh,
                            dict(region=region, priority=1, text="Цель из чата клана"),
                            {z["region"]: z for z in snapshot["lands"]},
                            int(time.time()),
                        )
                    target["proposal"] = False
    targets[tid] = target
    state.set("attack_targets", targets)
    try:
        result = await telegram.call(
            "sendRichMessage",
            {
                "chat_id": telegram.chat_id,
                "reply_parameters": {"message_id": message["message_id"]},
                "rich_message": {
                    "html": render_target(target, cfg),
                    "skip_entity_detection": True,
                },
            },
        )
    except MonitorError as exc:
        if getattr(exc, "code", 0):
            del targets[tid]
            state.set("attack_targets", targets)
        raise
    target.update(message_id=result["message_id"], send_pending=False)
    state.set("attack_targets", targets)


async def handle_callback(state, telegram, game, cfg, query):
    uid = query["from"]["id"]
    message = query.get("message", {})
    if message.get("chat", {}).get("id") != telegram.chat_id or query["from"].get(
        "is_bot"
    ):
        return
    fields = query.get("data", "").split(":")
    targets = state.get("attack_targets", {})
    sessions = {
        k: v
        for k, v in state.get("target_sessions", {}).items()
        if v["expires"] > time.time()
    }

    async def answer(text=None):
        await telegram.call(
            "answerCallbackQuery",
            {"callback_query_id": query["id"], **({"text": text} if text else {})},
        )

    if len(fields) == 4 and fields[:2] == ["t", "a"]:
        target = targets.get(fields[2])
        if (
            not target
            or fields[3] not in ("yes", "no")
            or target.get("message_unavailable")
            or message.get("message_id") != target.get("message_id")
        ):
            await answer("Цель недоступна.")
            return
        observe_target(target, await game.snapshot())
        ensure_shelter_members(target, state)
        state.set("attack_targets", targets)
        if target.get("closed"):
            await answer("Эта осада завершилась.")
            return
        member_id = attendance_member(target, query["from"], state)
        if member_id is None:
            await answer("Не удалось сопоставить ваш Telegram с участником клана.")
            return
        sessions = {
            k: v
            for k, v in sessions.items()
            if (v["uid"], v["target"], v["kind"]) != (uid, target["id"], "attendance")
        }
        token = secrets.token_hex(8)
        attending = fields[3] == "yes"
        session = {
            "uid": uid,
            "target": target["id"],
            "kind": "attendance",
            "member_id": member_id,
            "attending": attending,
            "expires": time.time() + 3600,
        }
        sessions[token] = session
        state.set("target_sessions", sessions)
        question = (
            "Ты точно успеешь придти?" if attending else "Ты точно не успеешь придти?"
        )
        html = (
            "<h3>"
            + question
            + "</h3><tg-button-row>"
            + button(f"t:c:{token}:yes", "Да", "success")
            + button(f"t:c:{token}:no", "Нет", "danger")
            + "</tg-button-row>"
        )
        result = await telegram.call(
            "sendRichMessage",
            {
                "chat_id": telegram.chat_id,
                "ephemeral_message_parameters": {
                    "receiver_user_id": uid,
                    "callback_query_id": query["id"],
                },
                "rich_message": {"html": html, "skip_entity_detection": True},
            },
        )
        session["message_id"] = result["ephemeral_message_id"]
        state.set("target_sessions", sessions)
        await answer()
        return
    if len(fields) == 4 and fields[:2] == ["t", "c"]:
        token, action = fields[2:]
        session = sessions.get(token)
        if (
            not session
            or session["kind"] != "attendance"
            or session["uid"] != uid
            or action not in ("yes", "no")
            or not session.get("message_id")
            or message.get("ephemeral_message_id") != session["message_id"]
        ):
            await answer(
                "Подтверждение устарело. Нажмите кнопку в карточке цели заново."
            )
            return
        target = targets.get(session["target"])
        if not target or target.get("message_unavailable"):
            await answer("Цель недоступна.")
            return
        if action == "yes":
            observe_target(target, await game.snapshot())
            if target.get("closed"):
                state.set("attack_targets", targets)
                await answer("Эта осада завершилась.")
                return
            ensure_shelter_members(target, state)
            if attendance_member(target, query["from"], state) != session["member_id"]:
                await answer("Не удалось сопоставить ваш Telegram с участником клана.")
                return
            target.setdefault("attendance", {})[str(uid)] = {
                "member_id": session["member_id"],
                "attending": session["attending"],
            }
            hq_ops.chat_answer(state, target, uid, "attending", session["attending"])
            target["dirty"] = True
        del sessions[token]
        # Consume confirmation together with the choice; duplicate clicks cannot overwrite newer choices.
        state.set_many({"attack_targets": targets, "target_sessions": sessions})
        if action == "yes":
            await edit_target(telegram, target, cfg)
            target["dirty"] = False
            state.set("attack_targets", targets)
        html = (
            (
                "<p>✅ Успею. Ваш урон учитывается.</p>"
                if session["attending"]
                else "<p>✅ Не успею. Ваш урон не учитывается.</p>"
            )
            if action == "yes"
            else "<p>Выбор не изменён.</p>"
        )
        await telegram.call(
            "editEphemeralMessageText",
            {
                "chat_id": telegram.chat_id,
                "receiver_user_id": uid,
                "ephemeral_message_id": session["message_id"],
                "rich_message": {"html": html, "skip_entity_detection": True},
            },
        )
        await answer()
        return
    if len(fields) == 4 and fields[:2] == ["t", "o"]:
        target = targets.get(fields[2])
        kind = fields[3]
        if (
            not target
            or kind not in AMMO
            or message.get("message_id") != target.get("message_id")
        ):
            await answer("Цель недоступна.")
            return
        observe_target(target, await game.snapshot())
        state.set("attack_targets", targets)
        if target.get("closed"):
            await edit_target(telegram, target, cfg)
            state.set("attack_targets", targets)
            await answer("Эта осада завершилась.")
            return
        # Opening a new editor invalidates older editors for this user/item/target.
        sessions = {
            k: v
            for k, v in sessions.items()
            if (v["uid"], v["target"], v["kind"]) != (uid, target["id"], kind)
        }
        token = secrets.token_hex(8)
        session = {
            "uid": uid,
            "target": target["id"],
            "kind": kind,
            "revision": 0,
            "count": target["contributions"].get(str(uid), {}).get(kind, 0),
            "expires": time.time() + 3600,
        }
        sessions[token] = session
        state.set("target_sessions", sessions)
        result = await telegram.call(
            "sendRichMessage",
            {
                "chat_id": telegram.chat_id,
                "ephemeral_message_parameters": {
                    "receiver_user_id": uid,
                    "callback_query_id": query["id"],
                },
                "rich_message": {
                    "html": render_counter(session, token),
                    "skip_entity_detection": True,
                },
            },
        )
        session["message_id"] = result["ephemeral_message_id"]
        state.set("target_sessions", sessions)
        await answer()
        return
    if len(fields) != 5 or fields[:2] != ["t", "s"]:
        await answer("Неизвестная кнопка.")
        return
    token, revision, action = fields[2:]
    session = sessions.get(token)
    if (
        not session
        or session["kind"] not in AMMO
        or session["uid"] != uid
        or str(session["revision"]) != revision
        or session.get("message_id") != message.get("ephemeral_message_id")
        or action not in ("minus", "plus", "save")
    ):
        await answer("Откройте счётчик заново: эта кнопка устарела.")
        return
    target = targets[session["target"]]
    if action == "save":
        observe_target(target, await game.snapshot())
        if target.get("closed"):
            state.set("attack_targets", targets)
            await edit_target(telegram, target, cfg)
            state.set("attack_targets", targets)
            await answer("Эта осада завершилась.")
            return
        hq_ops.chat_answer(state, target, uid, session["kind"], session["count"] > 0)
        target["contributions"].setdefault(str(uid), {})[session["kind"]] = session[
            "count"
        ]
        target["dirty"] = True
        del sessions[token]
        state.set_many({"attack_targets": targets, "target_sessions": sessions})
        await edit_target(telegram, target, cfg)
        target["dirty"] = False
        state.set("attack_targets", targets)
        html = f"<p>✅ Сохранено: {AMMO[session['kind']][0]} × {session['count']}</p>"
    else:
        session["count"] = max(
            0, min(MAX_COUNT, session["count"] + (1 if action == "plus" else -1))
        )
        session["revision"] += 1
        state.set("target_sessions", sessions)
        html = render_counter(session, token)
    await telegram.call(
        "editEphemeralMessageText",
        {
            "chat_id": telegram.chat_id,
            "receiver_user_id": uid,
            "ephemeral_message_id": session["message_id"],
            "rich_message": {"html": html, "skip_entity_detection": True},
        },
    )
    await answer()


async def process_updates(state, telegram, game, cfg):
    for update in state.get("target_updates", []):
        unavailable = False
        try:
            if hq_roles.link_update(update):
                await hq_roles.chat_link(state, telegram, game, cfg, update)
            elif "callback_query" in update:
                await handle_callback(
                    state, telegram, game, cfg, update["callback_query"]
                )
            elif siege_routes.COMMAND.match(update.get("message", {}).get("text", "")):
                await create_recommendations(state, telegram, game, cfg, update)
            else:
                await create_target(state, telegram, game, cfg, update)
        except MonitorError as exc:
            # Do not let a dead callback or unavailable inventory block every user.
            # Saved contributions survive publication failures and are republished
            # by refresh_targets. Never expose transport details in the group.
            if "callback_query" not in update:
                unavailable = missing_message(exc, "message to be replied not found")
                if not unavailable:
                    try:
                        await telegram.call(
                            "sendMessage",
                            {
                                "chat_id": telegram.chat_id,
                                "reply_parameters": {
                                    "message_id": update["message"]["message_id"]
                                },
                                "text": "Не удалось подготовить цель. Проверьте сообщения бота перед повтором "
                                "/target; данные игры или Telegram временно недоступны.",
                            },
                        )
                    except MonitorError as reply_error:
                        if not missing_message(
                            reply_error, "message to be replied not found"
                        ):
                            raise
                        unavailable = True
            else:
                try:
                    await telegram.call(
                        "answerCallbackQuery",
                        {
                            "callback_query_id": update["callback_query"]["id"],
                            "text": "Не удалось обновить сообщение. Откройте счётчик заново.",
                        },
                    )
                except MonitorError:
                    pass
            LOG.warning(
                "target_action_failed update_id=%s message_id=%s %s",
                update["update_id"],
                update.get("message", {}).get("message_id"),
                exc,
            )
        pending = [
            u
            for u in state.get("target_updates", [])
            if u["update_id"] != update["update_id"]
        ]
        if unavailable:
            archive = state.get("unavailable_target_updates", [])
            archive.append(
                {
                    "update": update,
                    "reason": "reply_message_not_found",
                    "at": datetime.now(timezone.utc).isoformat(),
                }
            )
            state.set_many(
                {"target_updates": pending, "unavailable_target_updates": archive}
            )
        else:
            state.set("target_updates", pending)


async def create_recommendations(state, telegram, game, cfg, update):
    from .siege_messages import create

    await create(state, telegram, game, cfg, update)
