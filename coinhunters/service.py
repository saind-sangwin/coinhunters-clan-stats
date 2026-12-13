from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .common import MonitorError
from .contributions import get
from .emojis import rich_emoji_ids
from .render import parse_time

LOG = logging.getLogger("coinhunters")


class APIError(MonitorError):
    def __init__(self, message, code=0, retry_after=0):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class State:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.db.commit()

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        self.set_many({key: value})

    def set_many(self, values):
        """Persist a batch in one SQLite transaction."""

        with self.db:
            self.db.executemany(
                "INSERT INTO kv VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                [
                    (key, json.dumps(value, ensure_ascii=False))
                    for key, value in values.items()
                ],
            )


def validate_snapshot(result):
    if not isinstance(result, dict) or not isinstance(result.get("lands"), list):
        raise MonitorError("Game schema changed: lands missing.")
    seen = set()
    for land in result["lands"]:
        if not isinstance(land, dict) or not isinstance(land.get("region"), str):
            raise MonitorError("Game schema changed: invalid region.")
        if land["region"] in seen:
            raise MonitorError("Game schema changed: duplicate region.")
        seen.add(land["region"])
        if land.get("state") not in ("free", "owned", "siege"):
            raise MonitorError("Game schema changed: unknown land state.")
        if land["state"] != "siege":
            continue
        try:
            parse_time(land["siegeEndsAt"])
            parse_time(land["siegeStartAt"])
            if not isinstance(land["standings"], list):
                raise ValueError()
            clan_ids = set()
            for standing in land["standings"]:
                clan = standing["clan"]
                if not isinstance(clan["id"], str) or not isinstance(clan["tag"], str):
                    raise ValueError()
                if clan["id"] in clan_ids:
                    raise ValueError()
                clan_ids.add(clan["id"])
                if type(standing["damage"]) is not int or standing["damage"] < 0:
                    raise ValueError()
        except (TypeError, KeyError, ValueError, AttributeError):
            raise MonitorError("Game schema changed: invalid siege data.") from None
    # A completely empty map is suspicious, not evidence of zero sieges.
    if not seen:
        raise MonitorError("Game returned an empty map; retaining last good data.")
    return result


class Game:
    def __init__(self):
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(18, connect=8), follow_redirects=False
        )

    async def snapshot(self):
        result = await get(self, "/lands")
        validate_snapshot(result)
        return result


class MessageState:
    """Independent publication state; both message slots share destination identity."""

    KEYS = {
        "message_id",
        "format",
        "send_pending",
        "last_publish",
        "message_receipt",
        "published_part",
        "pin_confirmed",
    }

    def __init__(self, state, slot):
        self.state, self.slot = state, slot

    def key(self, key):
        return f"{key}_{self.slot}" if self.slot != 1 and key in self.KEYS else key

    def get(self, key, default=None):
        return self.state.get(self.key(key), default)

    def set(self, key, value):
        self.state.set(self.key(key), value)


class Telegram:
    def __init__(self, cfg, state, *, slot=1):
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(20, connect=8), follow_redirects=False
        )
        self.cfg, self.state = cfg, MessageState(state, slot)
        self.pin_message = slot == 1
        self.base = "https://api.telegram.org/bot" + cfg["bot_token"] + "/"
        self.chat_id = None
        self.bot_id = None
        self.bot_username = None
        self.pinned_this_run = False

    async def call(self, method, payload=None, *, files=None):
        # Reply keyboards are not a supported bot interface.
        markup = (payload or {}).get("reply_markup") or {}
        if isinstance(markup, dict) and "keyboard" in markup:
            raise MonitorError("Reply keyboards are disabled")
        if (
            method in ("sendMessage", "sendRichMessage")
            and payload
            and isinstance(payload.get("chat_id"), int)
            and payload["chat_id"] > 0
            and not markup
        ):
            payload = {**payload, "reply_markup": {"remove_keyboard": True}}
        request_base = self.base
        try:
            if files:
                form = {
                    key: value
                    if isinstance(value, str)
                    else json.dumps(value, ensure_ascii=False)
                    for key, value in (payload or {}).items()
                }
                response = await self.http.post(
                    request_base + method,
                    data=form,
                    files=files,
                    timeout=httpx.Timeout(45, connect=8),
                )
            else:
                response = await self.http.post(
                    request_base + method, json=payload or {}
                )
            data = response.json()
        except (httpx.HTTPError, ValueError):
            # Never propagate the request URL: it contains the bot token.
            raise APIError(f"Telegram {method}: network/response failure.") from None
        if not isinstance(data, dict):
            raise APIError(f"Telegram {method}: invalid response.")
        if data.get("ok") is not True:
            desc = str(data.get("description", "Unknown Telegram error"))
            desc = desc.replace(self.cfg["bot_token"], "[redacted]")[:180]
            raise APIError(
                f"Telegram {method}: {desc}",
                data.get("error_code", response.status_code),
                data.get("parameters", {}).get("retry_after", 0),
            )
        return data["result"]

    async def initialize(self):
        me = await self.call("getMe")
        self.bot_id = me["id"]
        self.bot_username = me.get("username", "")
        chat = await self.call("getChat", {"chat_id": self.cfg["chat_id"]})
        self.chat_id = chat["id"]
        expected = self.state.get("destination")
        destination = {"chat_id": self.chat_id, "bot_id": self.bot_id}
        if expected and expected != destination:
            raise MonitorError(
                "Destination/bot differs from existing state. Use a separate state directory."
            )
        self.state.set("destination", destination)
        if (
            self.pin_message
            and chat.get("pinned_message", {}).get("message_id")
            == self.state.get("message_id")
            and self.state.get("message_id")
        ):
            self.pinned_this_run = True
            self.state.set("pin_confirmed", self.state.get("message_id"))
        elif (
            self.pin_message
            and self.state.get("message_id")
            and self.state.get("pin_confirmed") == self.state.get("message_id")
        ):
            self.pinned_this_run = True
        member = await self.call(
            "getChatMember", {"chat_id": self.chat_id, "user_id": self.bot_id}
        )
        if chat["type"] == "channel" and not (
            member.get("can_post_messages") and member.get("can_edit_messages")
        ):
            raise MonitorError("Bot needs post/edit rights in the channel.")

    async def publish(self, rich_html, plain_html, images=None, *, show_keyboard=True):
        expected_emoji = Counter(
            re.findall(r'<tg-emoji emoji-id="([0-9]+)"', rich_html)
        )
        if sum(expected_emoji.values()) > 100:
            raise MonitorError(
                "A message exceeds 100 custom emoji; publication was not attempted."
            )
        content_hash = hashlib.sha256(rich_html.encode("utf-8")).hexdigest()
        if self.chat_id is None:
            await self.initialize()
        mode = self.state.get("format", "rich")
        mid = self.state.get("message_id")
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": "🎮 Открыть CoinHunters",
                        "url": "https://t.me/CoinHuntersGameBot/app",
                    }
                ]
            ]
        }
        if not show_keyboard:
            keyboard = {"inline_keyboard": []}
        body = {"chat_id": self.chat_id, "reply_markup": keyboard}
        files = {}
        if mode == "rich":
            body["rich_message"] = {"html": rich_html, "skip_entity_detection": True}
            if images:
                body["rich_message"]["media"] = [
                    {
                        "id": item["name"],
                        "media": {"type": "photo", "media": "attach://" + item["name"]},
                    }
                    for item in images
                ]
                files = {
                    item["name"]: (item["name"] + ".png", item["data"], "image/png")
                    for item in images
                }
        else:
            if len(re.sub("<[^>]+>", "", plain_html).encode("utf-16-le")) // 2 > 4096:
                raise MonitorError(
                    "Full siege list exceeds classic Telegram limit; enable rich format."
                )
            body.update(
                text=plain_html,
                parse_mode="HTML",
                link_preview_options={"is_disabled": True},
            )
        if mid:
            body["message_id"] = mid
            try:
                result = await self.call(
                    "editMessageText", body, **({"files": files} if files else {})
                )
            except APIError as exc:
                if "message is not modified" in str(exc):
                    result = {"message_id": mid}
                    receipt = self.state.get("message_receipt", {})
                    if (
                        receipt.get("content_hash") == content_hash
                        and receipt.get("message_id") == mid
                    ):
                        result.update(receipt["message"])
                elif "message to edit not found" in str(exc):
                    # A deleted board can be recreated, but never on a timeout or generic 400.
                    self.state.set("message_id", None)
                    self.state.set("pin_confirmed", None)
                    self.pinned_this_run = False
                    return await self.publish(
                        rich_html, plain_html, images, show_keyboard=show_keyboard
                    )
                else:
                    raise
        else:
            if self.state.get("send_pending"):
                raise MonitorError(
                    "Previous initial send has unknown outcome. Check channel before resetting send_pending."
                )
            reply_to = self.cfg.get("board_reply_to_message_id")
            if reply_to is not None:
                if type(reply_to) is not int or reply_to <= 0:
                    raise MonitorError(
                        "board_reply_to_message_id must be a positive integer."
                    )
                # A reply-created rich board retains custom emoji on edits in
                # affected Telegram groups. Never silently send standalone if
                # its parent is missing; that would lose this property.
                body["reply_parameters"] = {
                    "message_id": reply_to,
                    "allow_sending_without_reply": False,
                }
            body["disable_notification"] = True
            self.state.set("send_pending", True)
            try:
                result = await self.call(
                    "sendRichMessage" if mode == "rich" else "sendMessage",
                    body,
                    **({"files": files} if files else {}),
                )
            except APIError as exc:
                if exc.code:  # Explicit API rejection means no message was sent.
                    self.state.set("send_pending", False)
                if mode == "rich" and exc.code == 404:
                    self.state.set("format", "html")
                    return await self.publish(
                        rich_html, plain_html, images, show_keyboard=show_keyboard
                    )
                raise
            mid = result["message_id"]
            self.state.set("message_id", mid)
            self.state.set("send_pending", False)
            self.state.set("format", mode)
        if self.pin_message and not self.pinned_this_run:
            await self.call(
                "pinChatMessage",
                {
                    "chat_id": self.chat_id,
                    "message_id": mid,
                    "disable_notification": True,
                },
            )
            self.state.set("pin_notice_poll_needed", True)
            self.pinned_this_run = True
            self.state.set("pin_confirmed", mid)
        emoji_status = {}
        if mode == "rich" and "rich_message" in result:
            actual_emoji = Counter(rich_emoji_ids(result["rich_message"]))
            emoji_status = {
                "custom_emojis_expected": sum(expected_emoji.values()),
                "custom_emojis_confirmed": sum(actual_emoji.values()),
                "custom_emojis_verified": actual_emoji == expected_emoji,
            }
            if actual_emoji != expected_emoji:
                LOG.warning(
                    "Telegram changed/omitted custom emoji; verify channel eligibility with audit."
                )
            self.state.set(
                "message_receipt",
                {
                    "message_id": mid,
                    "content_hash": content_hash,
                    "message": {
                        key: result[key]
                        for key in ("message_id", "date", "edit_date", "rich_message")
                        if key in result
                    },
                },
            )
        self.state.set(
            "last_publish",
            {
                "at": datetime.now(timezone.utc).isoformat(),
                "message_id": mid,
                "edit_date": result.get("edit_date"),
                "format": mode,
                **emoji_status,
            },
        )
        if emoji_status.get("custom_emojis_verified") is False:
            raise MonitorError(
                "Telegram changed or omitted custom emoji in the published message."
            )
        return mid
