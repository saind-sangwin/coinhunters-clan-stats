import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from coinhunters.board_lifecycle import ANCHOR_TEXT, clean_retired, publish_board
from coinhunters.common import MonitorError
from coinhunters.service import APIError, State, Telegram

CFG = {"chat_id": -10001, "bot_token": "test"}


def board(count):
    return [
        dict(
            emoji_count=0,
            placeholder=False,
            rich=f"<p>{count} {n}</p>",
            plain=f"{count} {n}",
        )
        for n in [1, 2]
    ]


class Relocation(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.db"
        self.state = State(self.path)
        self.state.set_many(
            {"message_id": 923, "message_id_2": 925, "pin_confirmed": 923}
        )
        self.http_patch = patch("coinhunters.service.httpx.AsyncClient")
        self.http_patch.start().return_value.aclose = AsyncMock()
        self.calls, self.deleted, self.sent, self.anchors = [], [], [], []
        self.fail_anchor = None
        self.pin, self.next_id, self.fail_send, self.fail_pin, self.fail_delete = (
            1000,
            1001,
            None,
            False,
            None,
        )
        self.make_clients()

    def make_clients(self):
        self.primary = Telegram(CFG | {"board_reply_to_message_id": 921}, self.state)
        self.secondary = Telegram(CFG, self.state, slot=2)
        self.primary.call = self.secondary.call = self.call

    async def asyncTearDown(self):
        self.http_patch.stop()
        self.state.db.close()
        self.temp.cleanup()

    async def call(self, method, payload=None):
        self.calls.append((method, payload))
        if method == "getMe":
            return {"id": 100}
        if method == "getChat":
            return {
                "id": -10001,
                "type": "supergroup",
                **({"pinned_message": {"message_id": self.pin}} if self.pin else {}),
            }
        if method == "getChatMember":
            return {"status": "administrator", "can_pin_messages": True}
        if method == "pinChatMessage":
            if self.fail_pin:
                raise APIError("pin rate limit", 429, 1)
            self.pin = payload["message_id"]
            return True
        if method == "unpinChatMessage":
            if self.pin == payload["message_id"]:
                self.pin = None
            return True
        if method == "deleteMessage":
            if self.fail_delete:
                raise self.fail_delete
            self.deleted.append(payload["message_id"])
            return True
        if method == "sendMessage":
            if self.fail_anchor:
                raise self.fail_anchor
            mid = self.next_id
            self.next_id += 1
            self.anchors.append(mid)
            return {"message_id": mid, "date": 100, "text": payload["text"]}
        if method == "sendRichMessage":
            if self.fail_send and len(self.sent) == 1:
                raise self.fail_send
            mid = self.next_id
            self.next_id += 1
            self.sent.append(mid)
        elif method == "editMessageText":
            mid = payload["message_id"]
        else:
            raise AssertionError(method)
        if "rich_message" not in payload:
            return {"message_id": mid, "text": payload["text"]}
        identities = re.findall(
            r'<tg-emoji emoji-id="([0-9]+)"', payload["rich_message"]["html"]
        )
        return {
            "message_id": mid,
            "date": 100,
            "rich_message": {
                "blocks": [
                    {
                        "type": "paragraph",
                        "text": [
                            {"type": "custom_emoji", "custom_emoji_id": i}
                            for i in identities
                        ],
                    }
                ]
            },
        }

    async def publish(self):
        return await publish_board(self.primary, self.secondary, board(15), self.state)

    def use_existing_parent(self, parent=1068):
        self.primary.cfg = self.primary.cfg | {
            "board_anchor_mode": "existing-message",
            "board_reply_to_message_id": parent,
        }

    async def test_explicit_parent_no_anchor_and_survives_restart_and_new_pin(self):
        self.state.set_many(
            {"message_id": None, "message_id_2": None, "pin_confirmed": None}
        )
        self.use_existing_parent()
        self.assertEqual(await self.publish(), [1001, 1002])
        self.assertEqual(self.anchors, [])
        self.assertEqual(self.state.get("board_parent_message_id"), 1068)
        self.assertIsNone(self.state.get("board_anchor_message_id"))
        self.assertEqual(self.deleted, [])
        self.state.db.close()
        self.state = State(self.path)
        self.make_clients()
        self.use_existing_parent()
        self.assertEqual(await self.publish(), [1001, 1002])
        self.assertEqual(self.sent, [1001, 1002])
        self.pin, self.next_id = 2000, 2001
        self.assertEqual(await self.publish(), [2001, 2002])
        sends = [p for m, p in self.calls if m == "sendRichMessage"]
        self.assertEqual(
            [p["reply_parameters"]["message_id"] for p in sends],
            [1068, 1001, 1068, 2001],
        )
        self.assertTrue(
            all(
                p["reply_parameters"]["allow_sending_without_reply"] is False
                for p in sends
            )
        )
        self.assertEqual(self.deleted, [1001, 1002])
        self.assertEqual(self.anchors, [])

    async def test_explicit_parent_partial_failure_resumes_without_duplicate(self):
        self.use_existing_parent()
        self.fail_send = APIError("second send rejected", 400)
        with self.assertRaises(APIError):
            await self.publish()
        self.assertEqual(self.deleted, [])
        self.make_clients()
        self.use_existing_parent()
        self.fail_send = None
        self.assertEqual(await self.publish(), [1001, 1002])
        self.assertEqual(self.sent, [1001, 1002])
        self.assertEqual(self.deleted, [923, 925])
        self.assertEqual(self.anchors, [])

    async def test_explicit_parent_unknown_send_stays_blocked(self):
        self.use_existing_parent()
        self.fail_send = APIError("unknown network outcome")
        with self.assertRaises(APIError):
            await self.publish()
        self.make_clients()
        self.use_existing_parent()
        self.fail_send = None
        with self.assertRaises(MonitorError):
            await self.publish()
        self.assertEqual(self.sent, [1001])
        self.assertEqual(self.deleted, [])

    async def test_explicit_parent_is_never_a_cleanup_target(self):
        self.use_existing_parent()
        await self.publish()
        self.state.set(
            "board_cleanup",
            [{"message_id": 1068, "destination": self.state.get("destination")}],
        )
        before = len(self.calls)
        with self.assertRaises(MonitorError):
            await clean_retired(self.primary, self.state)
        self.assertEqual(len(self.calls), before)

    async def test_invalid_explicit_parent_rejected_before_telegram_calls(self):
        for parent in (None, 0, -1, "1068", True):
            self.use_existing_parent(parent)
            with self.assertRaises(MonitorError):
                await self.publish()
        self.assertEqual(self.calls, [])

    async def test_new_pin_replies_moves_pins_first_then_deletes_only_old_posts(self):
        ids = await self.publish()
        self.assertEqual(ids, [1002, 1003])
        anchors = [p for m, p in self.calls if m == "sendMessage"]
        self.assertEqual(
            anchors,
            [{"chat_id": -10001, "text": ANCHOR_TEXT, "disable_notification": True}],
        )
        sends = [p for m, p in self.calls if m == "sendRichMessage"]
        self.assertEqual(
            [p["reply_parameters"]["message_id"] for p in sends], [1001, 1002]
        )
        self.assertTrue(
            all(
                "message_thread_id" not in p and p["disable_notification"]
                for p in sends
            )
        )
        pins = [p["message_id"] for m, p in self.calls if m == "pinChatMessage"]
        self.assertEqual(pins, [1002])
        self.assertTrue(
            all(
                p["disable_notification"]
                for m, p in self.calls
                if m == "pinChatMessage"
            )
        )
        self.assertEqual(self.deleted, [923, 925])
        methods = [m for m, p in self.calls]
        self.assertLess(
            max(i for i, m in enumerate(methods) if m == "sendRichMessage"),
            methods.index("pinChatMessage"),
        )
        self.assertLess(methods.index("pinChatMessage"), methods.index("deleteMessage"))
        self.assertIsNone(self.state.get("board_rotation"))
        self.assertEqual(self.state.get("board_cleanup"), [])
        self.assertTrue(self.state.get("last_publish")["custom_emojis_verified"])
        self.assertEqual(self.state.get("board_anchor_message_id"), 1001)
        self.assertEqual(self.state.get("board_parent_message_id"), 1001)
        self.assertEqual(self.state.get("board_external_pin_id"), 1000)

    async def test_own_pin_and_repeated_parent_do_not_repost_after_restart(self):
        await self.publish()
        await self.publish()
        self.state.db.close()
        self.state = State(self.path)
        self.make_clients()
        self.pin = (
            1000  # Cached getChat after pinning must not repeat a completed move.
        )
        self.assertEqual(await self.publish(), [1002, 1003])
        self.assertEqual(self.sent, [1002, 1003])
        self.assertEqual(self.anchors, [1001])
        self.pin, self.next_id = 2000, 2001
        self.assertEqual(await self.publish(), [2002, 2003])
        self.assertEqual(self.anchors, [1001, 2001])
        self.assertEqual(self.deleted, [923, 925, 1002, 1003, 1001])
        self.assertNotIn(1000, self.deleted)
        self.assertNotIn(2000, self.deleted)

    async def test_current_board_is_only_edited_without_external_pin(self):
        self.pin = 923
        self.state.set_many(
            {
                "board_anchor_message_id": 920,
                "board_parent_message_id": 920,
                "board_external_pin_id": 921,
            }
        )
        self.assertEqual(await self.publish(), [923, 925])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.anchors, [])
        self.assertEqual(self.deleted, [])

    async def test_second_send_rejection_keeps_old_board_and_resumes_same_first(self):
        self.fail_send = APIError("explicit rejection", 400)
        with self.assertRaises(APIError):
            await self.publish()
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.pin, 1000)
        self.assertEqual(self.state.get("board_rotation")["old_ids"], [923, 925])
        self.state.db.close()
        self.state = State(self.path)
        self.make_clients()
        self.fail_send = None
        self.assertEqual(await self.publish(), [1002, 1003])
        self.assertEqual(self.sent, [1002, 1003])
        self.assertEqual(self.anchors, [1001])

    async def test_unknown_send_never_duplicates_or_deletes_old_board(self):
        self.fail_send = APIError("unknown network outcome")
        with self.assertRaises(APIError):
            await self.publish()
        self.fail_send = None
        self.make_clients()
        with self.assertRaises(MonitorError):
            await self.publish()
        self.assertEqual(self.sent, [1002])
        self.assertEqual(self.anchors, [1001])
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.pin, 1000)

    async def test_pin_failure_preserves_old_posts_until_retry(self):
        self.fail_pin = True
        with self.assertRaises(APIError):
            await self.publish()
        self.assertEqual(self.sent, [1002, 1003])
        self.assertEqual(self.deleted, [])
        self.fail_pin = False
        self.assertEqual(await self.publish(), [1002, 1003])
        self.assertEqual(self.sent, [1002, 1003])
        self.assertEqual(self.anchors, [1001])
        self.assertEqual(self.deleted, [923, 925])

    async def test_cleanup_timeout_retries_known_ids_without_reposting(self):
        self.fail_delete = APIError("delete timeout")
        with self.assertRaises(APIError):
            await self.publish()
        self.assertIsNone(self.state.get("board_rotation"))
        self.assertEqual(len(self.state.get("board_cleanup")), 2)
        self.fail_delete = None
        await self.publish()
        self.assertEqual(self.sent, [1002, 1003])
        self.assertEqual(self.anchors, [1001])
        self.assertEqual(self.deleted, [923, 925])

    async def test_48_hour_limit_unpins_and_replaces_old_board_with_redirect(self):
        self.fail_delete = APIError("Bad Request: message can't be deleted", 400)
        await self.publish()
        unpins = [p["message_id"] for m, p in self.calls if m == "unpinChatMessage"]
        self.assertEqual(unpins, [923, 925])
        self.assertEqual(self.pin, 1002)
        redirects = [
            p
            for m, p in self.calls
            if m == "editMessageText" and p["message_id"] in (923, 925)
        ]
        self.assertEqual(len(redirects), 2)
        self.assertTrue(
            all("перенесён" in p["rich_message"]["html"] for p in redirects)
        )
        self.assertTrue(
            all(
                x["outcome"] == "redirected_cannot_delete"
                for x in self.state.get("board_cleanup_history")
            )
        )

    async def test_cleanup_refuses_current_board_and_reply_parent(self):
        await self.publish()
        for mid in (1000, 1001, 1002, 1003):
            self.state.set(
                "board_cleanup",
                [{"message_id": mid, "destination": self.state.get("destination")}],
            )
            before = len(self.calls)
            with self.assertRaises(MonitorError):
                await clean_retired(self.primary, self.state)
            self.assertEqual(len(self.calls), before)

    async def test_existing_unknown_send_not_reset_by_new_pin(self):
        self.state.set("send_pending_2", True)
        with self.assertRaises(MonitorError):
            await self.publish()
        self.assertTrue(self.state.get("send_pending_2"))
        self.assertEqual(self.state.get("message_id"), 923)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.anchors, [])

    async def test_existing_comment_board_migrates_even_when_its_pin_is_current(self):
        self.pin = 923
        self.state.set("board_parent_message_id", 921)
        self.assertEqual(await self.publish(), [1002, 1003])
        self.assertEqual(self.deleted, [923, 925])
        self.assertNotIn(921, self.deleted)
        self.pin = 921  # A cached old external pin does not repeat the migration.
        await self.publish()
        self.assertEqual(self.anchors, [1001])

    async def test_initial_board_also_uses_standalone_anchor_and_pins_after_both_parts(
        self,
    ):
        self.state.set_many(
            {"message_id": None, "message_id_2": None, "pin_confirmed": None}
        )
        self.assertEqual(await self.publish(), [1002, 1003])
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.anchors, [1001])
        methods = [m for m, p in self.calls]
        self.assertLess(methods.index("sendMessage"), methods.index("sendRichMessage"))
        self.assertLess(
            max(i for i, m in enumerate(methods) if m == "sendRichMessage"),
            methods.index("pinChatMessage"),
        )

    async def test_anchor_rejection_retries_without_removing_old_posts(self):
        self.fail_anchor = APIError("anchor rejected", 400)
        with self.assertRaises(APIError):
            await self.publish()
        self.assertFalse(self.state.get("board_anchor_send_pending"))
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.sent, [])
        self.fail_anchor = None
        self.make_clients()
        await self.publish()
        self.assertEqual(self.anchors, [1001])
        self.assertEqual(self.deleted, [923, 925])

    async def test_anchor_timeout_remains_blocked_after_restart(self):
        self.fail_anchor = APIError("unknown anchor outcome")
        with self.assertRaises(APIError):
            await self.publish()
        self.assertTrue(self.state.get("board_anchor_send_pending"))
        self.state.db.close()
        self.state = State(self.path)
        self.make_clients()
        self.fail_anchor = None
        with self.assertRaises(MonitorError):
            await self.publish()
        self.assertEqual(sum(m == "sendMessage" for m, p in self.calls), 1)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.deleted, [])

    async def test_interrupted_legacy_move_is_migrated_without_deleting_channel_parent(
        self,
    ):
        self.state.set_many(
            {
                "destination": {"chat_id": -10001, "bot_id": 100},
                "board_rotation": {
                    "parent_id": 1000,
                    "old_ids": [800, 801],
                    "destination": {"chat_id": -10001, "bot_id": 100},
                },
                "message_id": 923,
                "message_id_2": None,
                "board_parent_message_id": 1000,
            }
        )
        await self.publish()
        self.assertEqual(self.deleted, [800, 801, 923])
        self.assertNotIn(1000, self.deleted)
        self.assertEqual(self.anchors, [1001])

    async def test_all_three_old_posts_stay_until_complete_new_triplet(self):
        self.state.set_many(
            {
                "board_anchor_message_id": 920,
                "board_parent_message_id": 920,
                "board_external_pin_id": 921,
            }
        )
        self.fail_send = APIError("second board send rejected", 400)
        with self.assertRaises(APIError):
            await self.publish()
        self.assertEqual(self.state.get("board_rotation")["old_ids"], [923, 925, 920])
        self.assertEqual(self.deleted, [])
        self.fail_send = None
        self.make_clients()
        await self.publish()
        self.assertEqual(self.deleted, [923, 925, 920])
        self.assertEqual(self.anchors, [1001])

    async def test_anchor_pinned_by_user_does_not_trigger_another_triplet(self):
        await self.publish()
        self.pin = 1001
        await self.publish()
        self.assertEqual(self.anchors, [1001])
        self.assertEqual(self.pin, 1002)

    async def test_old_anchor_redirect_uses_classic_text_on_48_hour_delete_limit(self):
        self.state.set_many(
            {
                "board_anchor_message_id": 920,
                "board_parent_message_id": 920,
                "board_external_pin_id": 921,
            }
        )
        self.fail_delete = APIError("Bad Request: message can't be deleted", 400)
        await self.publish()
        anchor_edit = next(
            p
            for m, p in self.calls
            if m == "editMessageText" and p["message_id"] == 920
        )
        self.assertIn("перенесён", anchor_edit["text"])
        self.assertNotIn("rich_message", anchor_edit)
        self.assertEqual(
            [p["message_id"] for m, p in self.calls if m == "unpinChatMessage"],
            [923, 925, 920],
        )
