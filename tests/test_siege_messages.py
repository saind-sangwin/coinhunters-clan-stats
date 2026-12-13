import copy
import unittest
from unittest.mock import AsyncMock, patch

from coinhunters import siege_messages as m
from coinhunters.service import APIError


class State:
    def __init__(self):
        self.data = {}

    def get(self, k, d=None):
        return copy.deepcopy(self.data.get(k, d))

    def set(self, k, v):
        self.data[k] = copy.deepcopy(v)

    def set_many(self, v):
        self.data.update(copy.deepcopy(v))


class Messages(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.s = State()
        self.t = AsyncMock()
        self.t.chat_id = -123
        self.t.bot_username = "bot"
        self.g = AsyncMock()
        self.g.snapshot.return_value = {"lands": []}
        self.old = {
            "chat_id": -123,
            "command_id": 10,
            "ids": [11, 12],
            "pending": False,
        }
        self.s.set(m.KEY, self.old)
        self.update = {
            "update_id": 20,
            "message": {"chat": {"id": -123}, "message_id": 21, "text": "/sieges"},
        }
        self.patches = [
            patch.object(m.siege_routes, "collect", new=AsyncMock(return_value={})),
            patch.object(m.siege_routes, "calculate", return_value={}),
            patch.object(
                m.siege_routes, "recommendations", return_value=["one", "two"]
            ),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    async def test_new_report_replaces_old_then_deletes_only_old_pair(self):
        async def call(method, body):
            if method == "sendRichMessage":
                self.assertEqual(self.s.get(m.KEY), self.old)
                return {"message_id": 30 + len(self.s.get(m.CANDIDATE)["ids"])}
            self.assertEqual(self.s.get(m.KEY)["ids"], [30, 31])
            return True

        self.t.call.side_effect = call
        await m.create(self.s, self.t, self.g, {}, self.update)
        calls = self.t.call.call_args_list
        self.assertEqual(
            [c.args[0] for c in calls], ["sendRichMessage"] * 2 + ["deleteMessage"] * 3
        )
        self.assertEqual([c.args[1]["message_id"] for c in calls[2:]], [11, 12, 10])
        self.assertEqual(self.s.get(m.KEY)["command_id"], 21)
        await m.create(self.s, self.t, self.g, {}, self.update)
        self.assertEqual(self.t.call.call_count, 5)

    async def test_uncertain_send_keeps_old_and_does_not_resend(self):
        self.t.call.side_effect = APIError("timeout", 0)
        with self.assertRaises(APIError):
            await m.create(self.s, self.t, self.g, {}, self.update)
        self.assertEqual(self.s.get(m.KEY), self.old)
        self.assertTrue(self.s.get(m.CANDIDATE)["pending"])
        await m.create(self.s, self.t, self.g, {}, self.update)
        self.assertEqual(self.t.call.call_count, 1)

    async def test_cycle_edits_saved_ids_without_sending(self):
        await m.refresh(self.s, self.t, self.g, {}, {"lands": ["new"]})
        self.assertEqual(
            [c.args[0] for c in self.t.call.call_args_list], ["editMessageText"] * 2
        )
        self.assertEqual(
            [c.args[1]["message_id"] for c in self.t.call.call_args_list], [11, 12]
        )
        m.siege_routes.collect.assert_awaited_once_with(
            self.s, self.g, {}, ["new"], force=True
        )

    async def test_failed_cleanup_retried_on_cycle(self):
        self.s.set(m.CLEANUP, [{"chat_id": -123, "message_id": 5}])
        self.t.call.side_effect = APIError("denied", 403)
        await m.cleanup(self.s, self.t)
        self.assertEqual(len(self.s.get(m.CLEANUP)), 1)
        self.t.call.side_effect = None
        await m.cleanup(self.s, self.t)
        self.assertEqual(self.s.get(m.CLEANUP), [])

    async def test_missing_message_not_recreated(self):
        self.t.call.side_effect = APIError("message to edit not found", 400)
        await m.refresh(self.s, self.t, self.g, {}, {"lands": []})
        self.assertTrue(self.s.get(m.KEY)["unavailable"])
        await m.refresh(self.s, self.t, self.g, {}, {"lands": []})
        self.assertEqual(self.t.call.call_count, 1)

    async def test_shrink_deletes_surplus_not_command(self):
        m.siege_routes.recommendations.return_value = ["one"]
        await m.refresh(self.s, self.t, self.g, {}, {"lands": []})
        self.assertEqual(self.s.get(m.KEY)["ids"], [11])
        self.t.call.assert_any_await(
            "deleteMessage", {"chat_id": -123, "message_id": 12}
        )
        self.assertEqual(self.t.call.call_count, 2)

    async def test_grow_ambiguous_send_is_not_repeated(self):
        self.old["ids"] = [11]
        self.s.set(m.KEY, self.old)

        async def call(method, body):
            if method == "sendRichMessage":
                raise APIError("timeout", 0)

        self.t.call.side_effect = call
        await m.refresh(self.s, self.t, self.g, {}, {"lands": []})
        await m.refresh(self.s, self.t, self.g, {}, {"lands": []})
        self.assertEqual(
            sum(c.args[0] == "sendRichMessage" for c in self.t.call.call_args_list), 1
        )

    async def test_other_chat_never_touched(self):
        self.t.chat_id = -456
        await m.refresh(self.s, self.t, self.g, {}, {"lands": []})
        await m.create(self.s, self.t, self.g, {}, self.update)
        self.t.call.assert_not_awaited()
