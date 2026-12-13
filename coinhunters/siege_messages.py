"""Durable, replaceable /sieges report. Only tracked messages are edited/deleted."""

import logging

from . import siege_routes
from .common import MonitorError

LOG = logging.getLogger("coinhunters")
KEY = "siege_report_v1"
CANDIDATE = "siege_report_candidate_v1"
CLEANUP = "siege_report_cleanup_v1"


def retire(state, record):
    queue = state.get(CLEANUP, [])
    if not record:
        return queue
    for mid in record.get("ids", []) + [record["command_id"]]:
        item = {"chat_id": record["chat_id"], "message_id": mid}
        if item not in queue:
            queue.append(item)
    return queue


async def cleanup(state, telegram):
    for item in list(state.get(CLEANUP, [])):
        if item["chat_id"] != telegram.chat_id:
            continue
        try:
            await telegram.call("deleteMessage", item)
        except MonitorError as exc:
            if not (
                getattr(exc, "code", 0) == 400
                and "message to delete not found" in str(exc).lower()
            ):
                LOG.warning(
                    "siege_report_cleanup_deferred message_id=%s", item["message_id"]
                )
                continue
        state.set(CLEANUP, [i for i in state.get(CLEANUP, []) if i != item])


async def publish_page(state, telegram, record, key, html):
    # Persist before sending; a timeout can mean Telegram accepted the message.
    if record.get("pending"):
        return False
    record["pending"] = True
    state.set(key, record)
    result = await telegram.call(
        "sendRichMessage",
        {
            "chat_id": record["chat_id"],
            "reply_parameters": {"message_id": record["command_id"]},
            "rich_message": {"html": html, "skip_entity_detection": True},
        },
    )
    record["ids"].append(result["message_id"])
    record["pending"] = False
    state.set(key, record)
    return True


async def create(state, telegram, game, cfg, update):
    message = update["message"]
    match = siege_routes.COMMAND.match(message["text"])
    if match.group(1) and match.group(1).lower() != str(telegram.bot_username).lower():
        return
    if message["chat"]["id"] != telegram.chat_id:
        return
    seen = state.get("siege_recommendation_updates", [])
    if update["update_id"] in seen:
        return
    lands = (await game.snapshot())["lands"]
    data = await siege_routes.collect(state, game, cfg, lands, force=True)
    pages = siege_routes.recommendations(siege_routes.calculate(data, tours=True))
    previous_candidate = state.get(CANDIDATE)
    # Only retire a failed candidate, never the report already promoted to active.
    active = state.get(KEY)
    if previous_candidate and previous_candidate != active:
        state.set(CLEANUP, retire(state, previous_candidate))
    record = {
        "chat_id": telegram.chat_id,
        "command_id": message["message_id"],
        "ids": [],
        "pending": False,
    }
    state.set_many(
        {
            "siege_recommendation_updates": (seen + [update["update_id"]])[-100:],
            CANDIDATE: record,
        }
    )
    for html in pages:
        await publish_page(state, telegram, record, CANDIDATE, html)
    # Delete the previous report only after every page of the replacement exists.
    state.set_many({KEY: record, CANDIDATE: None, CLEANUP: retire(state, active)})
    await cleanup(state, telegram)


async def refresh(state, telegram, game, cfg, snapshot):
    await cleanup(state, telegram)
    record = state.get(KEY)
    if not record or record["chat_id"] != telegram.chat_id or record.get("unavailable"):
        return
    try:
        data = await siege_routes.collect(
            state, game, cfg, snapshot["lands"], force=True
        )
        pages = siege_routes.recommendations(siege_routes.calculate(data, tours=True))
        for index, html in enumerate(pages):
            if index >= len(record["ids"]):
                if not await publish_page(state, telegram, record, KEY, html):
                    return
                continue
            try:
                await telegram.call(
                    "editMessageText",
                    {
                        "chat_id": record["chat_id"],
                        "message_id": record["ids"][index],
                        "rich_message": {"html": html, "skip_entity_detection": True},
                    },
                )
            except MonitorError as exc:
                text = str(exc).lower()
                if (
                    getattr(exc, "code", 0) == 400
                    and "message to edit not found" in text
                ):
                    record["unavailable"] = True
                    state.set(KEY, record)
                    return  # Never recreate a manually deleted report on its own.
                if "message is not modified" not in text:
                    raise
        if len(record["ids"]) > len(pages):
            queue = state.get(CLEANUP, [])
            queue.extend(
                {"chat_id": record["chat_id"], "message_id": mid}
                for mid in record["ids"][len(pages) :]
            )
            record["ids"] = record["ids"][: len(pages)]
            state.set_many({KEY: record, CLEANUP: queue})
            await cleanup(state, telegram)
    except MonitorError:
        LOG.warning("siege_report_refresh_unavailable")
