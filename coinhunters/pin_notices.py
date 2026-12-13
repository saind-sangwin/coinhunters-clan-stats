"""Delete only observed service notices for pins made by this bot on its board."""

from datetime import datetime, timezone

from .common import MonitorError


def board_ids(state):
    ids = {
        state.get("message_id"),
        state.get("message_id_2"),
        state.get("board_anchor_message_id"),
    }
    for item in state.get("board_rotation_history", []):
        ids.update(item["old_ids"])
        ids.update(item["new_ids"])
        ids.add(item.get("anchor_id"))
    ids.update((state.get("board_rotation") or {}).get("old_ids", []))
    ids.update(item["message_id"] for item in state.get("board_cleanup", []))
    return ids - {None}


def pending_from_updates(state, updates, chat_id):
    destination = state.get("destination", {})
    queue = state.get("pin_notice_cleanup", [])
    if destination.get("chat_id") != chat_id or not destination.get("bot_id"):
        return queue
    known = board_ids(state)
    seen = {
        item["message_id"]
        for item in queue + state.get("pin_notice_history", [])
        if item.get("destination") == destination
    }
    for update in updates:
        message = update.get("message", {})
        pinned = message.get("pinned_message", {})
        mid, target = message.get("message_id"), pinned.get("message_id")
        if (
            message.get("chat", {}).get("id") != chat_id
            or message.get("from", {}).get("id") != destination["bot_id"]
            or pinned.get("from", {}).get("id", destination["bot_id"])
            != destination["bot_id"]
            or target not in known
            or type(mid) is not int
            or mid <= 0
            or mid in known
            or mid in seen
            or mid == state.get("board_parent_message_id")
        ):
            continue
        queue.append(
            {
                "message_id": mid,
                "pinned_message_id": target,
                "destination": destination,
                "actor_id": destination["bot_id"],
                "kind": "pin_service",
                "date": message.get("date"),
                "update_id": update["update_id"],
            }
        )
        seen.add(mid)
    return queue


async def cleanup(state, telegram):
    queue = state.get("pin_notice_cleanup", [])
    if not queue:
        return
    if telegram.chat_id is None:
        await telegram.initialize()
    errors = []
    for item in list(queue):
        destination = state.get("destination", {})
        mid = item["message_id"]
        if (
            item.get("destination") != destination
            or telegram.chat_id != destination.get("chat_id")
            or item.get("actor_id") != destination.get("bot_id")
            or item.get("kind") != "pin_service"
            or mid == item.get("pinned_message_id")
            or mid in board_ids(state)
            or mid == state.get("board_parent_message_id")
        ):
            raise MonitorError(
                "Unsafe pin-notice cleanup target; no deletion attempted."
            )
        outcome = "deleted"
        try:
            await telegram.call(
                "deleteMessage", {"chat_id": telegram.chat_id, "message_id": mid}
            )
        except MonitorError as exc:
            if (
                getattr(exc, "code", 0) == 400
                and "message to delete not found" in str(exc).lower()
            ):
                outcome = "already_absent"
            else:
                # A failed old notice must not block deletion of newer ones.
                errors.append(exc)
                if getattr(exc, "retry_after", 0):
                    break
                continue
        history = state.get("pin_notice_history", [])
        record = {
            **item,
            "outcome": outcome,
            "at": datetime.now(timezone.utc).isoformat(),
        }
        history.append(record)
        queue = [pending for pending in queue if pending["message_id"] != mid]
        state.set_many(
            {
                "pin_notice_cleanup": queue,
                "pin_notice_history": history[-100:],
                "pin_notice_last_result": record,
            }
        )
    if errors:
        failure = MonitorError("Pin-notice cleanup pending: " + str(errors[0]))
        failure.retry_after = max(getattr(exc, "retry_after", 0) for exc in errors)
        raise failure
