"""Move our standalone anchor and two board posts, with durable recovery."""

from datetime import datetime, timezone
from html import escape

from .common import MonitorError
from .pagination import publish_messages
from .pin_notices import board_ids

ANCHOR_TEXT = "Информация об осадах"


def begin_rotation(
    state, primary, secondary, external_pin_id, *, previous=None, reply_parent_id=None
):
    old_ids = list((previous or {}).get("old_ids", []))
    old_ids.extend(
        [
            primary.state.get("message_id"),
            secondary.state.get("message_id"),
            state.get("board_anchor_message_id"),
        ]
    )
    if state.get("board_anchor_send_pending") or any(
        client.state.get("send_pending") for client in (primary, secondary)
    ):
        raise MonitorError(
            "Board send outcome is unknown; relocation requires operator inspection."
        )
    old_ids = list(dict.fromkeys(mid for mid in old_ids if mid))
    if external_pin_id and external_pin_id in old_ids:
        raise MonitorError("External pin cannot be one of our retired messages.")
    if reply_parent_id in old_ids:
        raise MonitorError(
            "Configured reply parent cannot be one of our retired messages."
        )
    journal = {
        "standalone_anchor": reply_parent_id is None,
        "reply_parent_id": reply_parent_id,
        "external_pin_id": external_pin_id,
        "old_ids": old_ids,
        "old_anchor_id": state.get("board_anchor_message_id"),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "destination": state.get("destination"),
    }
    changes = {
        "board_rotation": journal,
        "board_parent_message_id": reply_parent_id,
        "board_anchor_message_id": None,
        "board_anchor_send_pending": False,
        "board_anchor_receipt": None,
    }
    for client in (primary, secondary):
        for key in (
            "message_id",
            "last_publish",
            "message_receipt",
            "published_part",
            "pin_confirmed",
        ):
            changes[client.state.key(key)] = None
        changes[client.state.key("send_pending")] = False
    state.set_many(changes)
    primary.pinned_this_run = secondary.pinned_this_run = False
    return journal


async def ensure_anchor(primary, state):
    """Send without a reply/thread target; never duplicate an unknown send."""
    mid = state.get("board_anchor_message_id")
    if mid:
        return mid
    if state.get("board_anchor_send_pending"):
        raise MonitorError(
            "Anchor send outcome is unknown; inspect the chat before retrying."
        )
    state.set("board_anchor_send_pending", True)
    try:
        result = await primary.call(
            "sendMessage",
            {
                "chat_id": primary.chat_id,
                "text": ANCHOR_TEXT,
                "disable_notification": True,
            },
        )
    except MonitorError as exc:
        if getattr(exc, "code", 0):  # Explicit rejection, not an ambiguous timeout.
            state.set("board_anchor_send_pending", False)
        raise
    mid = result.get("message_id")
    if type(mid) is not int or mid <= 0:
        raise MonitorError(
            "Anchor send has no valid acknowledgement; inspect the chat."
        )
    state.set_many(
        {
            "board_anchor_message_id": mid,
            "board_parent_message_id": mid,
            "board_anchor_send_pending": False,
            "board_anchor_receipt": {
                key: result[key]
                for key in (
                    "message_id",
                    "date",
                    "text",
                    "reply_to_message",
                    "message_thread_id",
                )
                if key in result
            },
        }
    )
    return mid


def message_link(chat_id, message_id):
    value = str(chat_id)
    return (
        f"https://t.me/c/{value[4:]}/{message_id}" if value.startswith("-100") else None
    )


async def clean_retired(primary, state):
    """Retry known own IDs only. Never infer deletion targets from chat history."""
    queue = state.get("board_cleanup", [])
    while queue:
        item = queue[0]
        mid = item["message_id"]
        active = [
            state.get("message_id"),
            state.get("message_id_2"),
            state.get("board_anchor_message_id"),
        ]
        if (
            item.get("destination") != state.get("destination")
            or mid in active
            or mid == state.get("board_parent_message_id")
            or mid == state.get("board_external_pin_id")
        ):
            raise MonitorError(
                "Unsafe retired-board cleanup target; no deletion attempted."
            )
        outcome = "deleted"
        try:
            await primary.call(
                "deleteMessage", {"chat_id": primary.chat_id, "message_id": mid}
            )
        except MonitorError as exc:
            description = str(exc).lower()
            if (
                getattr(exc, "code", 0) == 400
                and "message to delete not found" in description
            ):
                outcome = "already_absent"
            elif getattr(exc, "code", 0) in (400, 403) and any(
                text in description
                for text in (
                    "message can't be deleted",
                    "message cannot be deleted",
                    "not enough rights",
                    "chat_admin_required",
                )
            ):
                # Telegram normally cannot delete messages older than 48 hours.
                # Keep only a redirect, and do not leave the obsolete board pinned.
                try:
                    await primary.call(
                        "unpinChatMessage",
                        {"chat_id": primary.chat_id, "message_id": mid},
                    )
                except MonitorError as unpin_error:
                    if not (
                        getattr(unpin_error, "code", 0) == 400
                        and any(
                            text in str(unpin_error).lower()
                            for text in (
                                "message to unpin not found",
                                "message is not pinned",
                            )
                        )
                    ):
                        raise
                link = message_link(primary.chat_id, active[0])
                target = (
                    f'<a href="{escape(link)}">новое сообщение</a>'
                    if link
                    else f"сообщение №{active[0]}"
                )
                text = f"<i>Мониторинг осад перенесён в {target}.</i>"
                body = {
                    "chat_id": primary.chat_id,
                    "message_id": mid,
                    "reply_markup": {"inline_keyboard": []},
                }
                if item.get("kind") == "anchor":
                    body.update(
                        text=text,
                        parse_mode="HTML",
                        link_preview_options={"is_disabled": True},
                    )
                else:
                    body["rich_message"] = {
                        "html": f"<p>{text}</p>",
                        "skip_entity_detection": True,
                    }
                outcome = "redirected_cannot_delete"
                try:
                    await primary.call("editMessageText", body)
                except MonitorError as edit_error:
                    if (
                        getattr(edit_error, "code", 0) == 400
                        and "message to edit not found" in str(edit_error).lower()
                    ):
                        outcome = "already_absent"
                    elif "message is not modified" not in str(edit_error).lower():
                        raise
            else:
                raise
        history = state.get("board_cleanup_history", [])
        history.append(
            {**item, "outcome": outcome, "at": datetime.now(timezone.utc).isoformat()}
        )
        queue = queue[1:]
        state.set_many(
            {"board_cleanup": queue, "board_cleanup_history": history[-100:]}
        )


async def publish_board(primary, secondary, parts, state):
    mode = primary.cfg.get("board_anchor_mode", "standalone")
    if mode not in ("standalone", "existing-message"):
        raise MonitorError("Unknown board_anchor_mode.")
    reply_parent = (
        primary.cfg.get("board_reply_to_message_id")
        if mode == "existing-message"
        else None
    )
    if mode == "existing-message" and (
        type(reply_parent) is not int or reply_parent <= 0
    ):
        raise MonitorError(
            "Existing-message mode requires a positive board_reply_to_message_id."
        )
    if primary.chat_id is None:
        await primary.initialize()
    rotation = state.get("board_rotation")
    if rotation and rotation.get("destination") != state.get("destination"):
        raise MonitorError(
            "Relocation journal destination does not match the current bot/chat."
        )
    chat = await primary.call("getChat", {"chat_id": primary.chat_id})
    latest_pin = chat.get("pinned_message", {}).get("message_id")
    known = board_ids(state)
    anchor = state.get("board_anchor_message_id")
    external = state.get("board_external_pin_id")
    if reply_parent is not None:
        if rotation and (
            rotation.get("standalone_anchor")
            or rotation.get("reply_parent_id") != reply_parent
        ):
            rotation = begin_rotation(
                state,
                primary,
                secondary,
                rotation.get("external_pin_id"),
                previous=rotation,
                reply_parent_id=reply_parent,
            )
        elif not rotation and (
            anchor
            or state.get("board_parent_message_id") != reply_parent
            or not state.get("message_id")
            or not state.get("message_id_2")
        ):
            external = (
                latest_pin if latest_pin and latest_pin not in known else external
            )
            rotation = begin_rotation(
                state, primary, secondary, external, reply_parent_id=reply_parent
            )
        elif (
            not rotation
            and latest_pin
            and latest_pin not in known
            and latest_pin != external
        ):
            rotation = begin_rotation(
                state, primary, secondary, latest_pin, reply_parent_id=reply_parent
            )
    elif rotation and not rotation.get("standalone_anchor"):
        # Migrate an interrupted old two-message move without losing any known
        # own posts. Its external reply parent is NEVER a deletion target.
        rotation = begin_rotation(
            state, primary, secondary, rotation.get("parent_id"), previous=rotation
        )
    elif not rotation and not anchor:
        # First launch or one-time migration away from channel-post comments.
        external = (
            latest_pin
            if latest_pin and latest_pin not in known
            else state.get(
                "board_external_pin_id",
                state.get(
                    "board_parent_message_id",
                    primary.cfg.get("board_reply_to_message_id"),
                ),
            )
        )
        rotation = begin_rotation(state, primary, secondary, external)
    elif (
        not rotation
        and latest_pin
        and latest_pin not in known
        and latest_pin != external
    ):
        rotation = begin_rotation(state, primary, secondary, latest_pin)
    anchor = None if reply_parent is not None else await ensure_anchor(primary, state)
    original_cfg = primary.cfg
    primary.cfg = primary.cfg | {
        "board_reply_to_message_id": reply_parent
        if reply_parent is not None
        else anchor
    }
    if not rotation and (
        not latest_pin or latest_pin == external or latest_pin == anchor
    ):
        primary.pinned_this_run = False
    # While moving, wait until BOTH parts are acknowledged before changing the pin.
    primary.pin_message = not bool(rotation)
    try:
        ids = await publish_messages(primary, secondary, parts)
    finally:
        primary.pin_message = True
        primary.cfg = original_cfg
    if rotation:
        await primary.call(
            "pinChatMessage",
            {
                "chat_id": primary.chat_id,
                "message_id": ids[0],
                "disable_notification": True,
            },
        )
        state.set("pin_notice_poll_needed", True)
        primary.pinned_this_run = True
        history = state.get("board_rotation_history", [])
        history.append(
            {
                **rotation,
                "new_ids": ids,
                "anchor_id": anchor,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        queue = state.get("board_cleanup", [])
        pending_ids = {item["message_id"] for item in queue}
        for mid in rotation["old_ids"]:
            if mid not in pending_ids:
                queue.append(
                    {
                        "message_id": mid,
                        "destination": rotation["destination"],
                        "kind": "anchor"
                        if mid == rotation.get("old_anchor_id")
                        else "board",
                    }
                )
        state.set_many(
            {
                "board_rotation": None,
                "pin_confirmed": ids[0],
                "board_external_pin_id": rotation["external_pin_id"],
                "board_rotation_history": history[-50:],
                "board_cleanup": queue,
            }
        )
    await clean_retired(primary, state)
    return ids
