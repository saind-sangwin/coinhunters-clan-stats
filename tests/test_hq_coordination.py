import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web

from coinhunters import contributions as c
from coinhunters import headquarters as hq
from coinhunters import hq_ops as ops
from coinhunters import hq_roles as roles
from coinhunters import hq_weeks as w
from coinhunters.service import State


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat()


def roster(points=0, name="Hunter"):
    return dict(
        id="a",
        leaderId="p",
        members=[
            dict(userId="p", user=dict(name=name), weeklyPoints=points, rank="Leader"),
            dict(userId="o", user=dict(name="Officer"), weeklyPoints=0, rank="Officer"),
            dict(userId="v", user=dict(name="Other"), weeklyPoints=0, rank="Veteran"),
        ],
    )


class Coordination(unittest.TestCase):
    def setUp(self):
        self.db = State(
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "local.db"
        )
        self.addCleanup(self.db.db.close)
        c.schema(self.db)
        self.t = w.monday(time.time())
        self.z = dict(
            region="mines",
            siegeStartAt=iso(self.t),
            siegeEndsAt=iso(self.t + 600),
            state="siege",
        )
        self.state = self.db
        self.u = {"id": 20, "username": "Hunter"}
        self.root = {"id": 30}

    def test_link_requires_confirmation_and_tracks_demotions(self):
        s = self.state
        k = roles.request_link(s, roster(), self.u, "Hunter", self.t)
        self.assertIsNone(roles.identity(s, 20))
        with self.assertRaises(web.HTTPForbidden):
            roles.decide(s, roster(), self.root, k, True, self.t)
        roles.decide(s, roster(), self.root, k, True, self.t, group_owner=True)
        self.assertEqual(roles.role(roster(), roles.identity(s, 20)), "Leader")
        self.assertIsNone(roles.identity(s, 21))
        k = roles.request_link(s, roster(), dict(id=21), "Officer", self.t)
        roles.decide(s, roster(), self.u, k, True, self.t)
        self.assertEqual(roles.role(roster(), roles.identity(s, 21)), "Officer")
        r = roster()
        r["members"][1]["rank"] = "Veteran"
        self.assertEqual(roles.role(r, roles.identity(s, 21)), "Member")
        with self.assertRaises(web.HTTPForbidden):
            roles.decide(s, roster(), self.u, k, True, self.t)

    def test_expired_and_duplicate(self):
        s = self.state
        k = roles.request_link(s, roster(), self.u, "Hunter", self.t)
        with self.assertRaises(web.HTTPForbidden):
            roles.decide(s, roster(), self.root, k, True, self.t + 90000)
        s.set("hq_links", {"22": "p"})
        with self.assertRaises(ValueError):
            roles.decide(s, roster(), self.root, k, True, self.t + 30, group_owner=True)

    def test_monday_reset_not_midnight_and_missing_coverage(self):
        for offset, points in [
            (-240, 145),
            (-60, 149),
            (180, 155),
            (300, 0),
            (490, 21),
        ]:
            c.save_roster(
                self.db,
                roster(points, "Before" if offset < 300 else "After"),
                self.t + offset,
            )
        bad = roster(200)
        bad["membersCount"] = 4
        c.save_roster(self.db, bad, self.t + 245)
        before = self.db.db.total_changes
        result = w.report(self.db.db, "a", self.t + 500, 0, 1, {}, 25)
        this, last = result["periods"]
        self.assertEqual(last["at"], self.t + 180)
        self.assertTrue(last["partial"])
        self.assertFalse(this["partial"])
        self.assertEqual((this["total"], last["total"]), (21, 155))
        self.assertEqual(result["people"][0]["previous"], 155)
        self.assertEqual(self.db.db.total_changes, before)
        self.assertNotIn("userId", json.dumps(result))
        self.assertFalse(w.load_weeks(self.db.db, "b", self.t + 500))
        self.assertTrue(w.load_weeks(self.db.db, "a", self.t + 1650)[0]["partial"])

    def test_gap_is_local(self):
        for t, points in [(-50, 50), (5, 0), (190, 5), (300, 15)]:
            c.save_roster(self.db, roster(points), self.t + t)
        c.snapshot(
            self.db,
            "a",
            "roster_gap",
            dict(start=self.t - 100, end=self.t - 20),
            self.t - 20,
        )
        self.assertFalse(w.load_weeks(self.db.db, "a", self.t + 310)[0]["partial"])
        c.snapshot(
            self.db,
            "a",
            "roster_gap",
            dict(start=self.t + 120, end=self.t + 185),
            self.t + 185,
        )
        self.assertTrue(w.load_weeks(self.db.db, "a", self.t + 310)[0]["partial"])

    def test_order_is_not_retroactive(self):
        s = self.state
        lands = {"mines": self.z}
        ops.track(s, lands, self.t)
        for t, priority in [(200, 2), (440, -1), (520, 0)]:
            hq.save_order(
                s, roster(), dict(region="mines", priority=priority), lands, self.t + t
            )
        changes = s.get("hq_log")[ops.key(self.z)]["changes"]
        self.assertEqual([row[1] for row in changes], [0, 2, -1, 0])
        self.assertFalse(hq.active_orders(s, lands, self.t + 550)[1])

    def test_readiness_never_rolls_to_next_siege(self):
        s = self.state
        ops.ready(s, self.z, "p", dict(bomb=True), self.t + 100)
        ops.ready(s, self.z, "p", dict(attending=False), self.t + 101)
        answer = s.get("hq_ready")[ops.key(self.z)]["answers"]["p"]
        self.assertTrue(answer["bomb"])
        self.assertFalse(answer["attending"])
        self.assertNotIn("dynamite", answer)
        with self.assertRaises(ValueError):
            ops.ready(s, self.z, "p", dict(attending=True), self.t + 601)
        with self.assertRaises(ValueError):
            ops.ready(s, self.z, "p", dict(unknown=True), self.t + 10)

    def test_reminder_is_once_per_threshold_and_event(self):
        z = dict(self.z, siegeEndsAt=iso(self.t + 7200))
        snapshot = dict(lands=[z, dict(z, region="port")])
        self.assertFalse(ops.digest(self.state, snapshot, self.t))
        for t in (1800, 5400, 6600):
            msgs = ops.digest(self.state, snapshot, self.t + t)
            self.assertEqual(len(msgs), 1)
            self.assertEqual(len(msgs[0].splitlines()), 3)
            self.assertEqual(ops.digest(self.state, snapshot, self.t + t + 60), [])
        z["state"] = "owned"
        ops.digest(self.state, snapshot, self.t + 7201)
        z["state"] = "free"
        self.assertIn(
            "Освободились", ops.digest(self.state, snapshot, self.t + 7500)[0]
        )

    def test_loss_unknown_then_ordered(self):
        t = self.t
        for at, value in [(100, 1), (300, 2), (600, 5)]:
            report = {
                "region": "mines",
                "from": iso(t),
                "to": iso(t + 600) if at == 600 else None,
                "attackerCount": 2,
                "totalDamage": value + 50,
                "attackers": [
                    dict(
                        userId="p",
                        clan=dict(id="a"),
                        name="Hunter",
                        damage=value,
                        hits=value,
                    ),
                    dict(
                        userId="e",
                        clan=dict(id="b"),
                        name="Opponent",
                        damage=50,
                        hits=1,
                    ),
                ],
            }
            c.save_siege(self.db, "a", report, t + at)
        c.snapshot(
            self.db,
            "a",
            "siege_history:mines",
            [dict(wonAt=iso(t + 600), clanId="b", damage=50, tag="B")],
            t + 620,
        )
        week = dict(start=t, end=t + 700)
        events, people = w.battles(
            self.db.db,
            "a",
            week,
            {ops.key(self.z): dict(end=t + 600, changes=[[t, 0], [t + 200, 2]])},
            25,
        )
        self.assertEqual((events[0]["won"], events[0]["place"]), (False, 2))
        self.assertEqual(
            [people["p"][k] for k in ["useful", "unknown", "other", "wide"]],
            [3, 1, 1, 5],
        )
        self.assertEqual(w.battles(self.db.db, "a", week, {}, 25)[1]["p"]["unknown"], 5)

    def test_verified_final_damage_replaces_interim_peak_in_statistics(self):
        t = self.t
        player = dict(userId="p", clan=dict(id="a"), name="Hunter", damage=3, hits=2)
        data = {
            "region": "mines",
            "from": iso(t),
            "to": None,
            "attackers": [player],
            "attackerCount": 1,
            "totalDamage": 3,
        }
        c.save_siege(self.db, "a", data, t + 50)
        player.update(damage=1, hits=1)
        data.update(to=iso(t + 600), totalDamage=1)
        c.save_siege(self.db, "a", data, t + 620)
        history = [dict(wonAt=iso(t + 600), clanId="a", damage=1, tag="A")]
        c.reconcile_stats_win(
            self.db, "a", "mines", data, [dict(history[0], damage=2)], t + 620
        )
        with self.assertRaises(c.MonitorError):
            c.check_siege_history(self.db, "a", "mines", history, t)
        c.reconcile_stats_win(self.db, "a", "mines", data, history, t + 620)
        c.check_siege_history(self.db, "a", "mines", history, t)
        c.snapshot(self.db, "a", "siege_history:mines", history, t + 620)
        events, people = w.battles(self.db.db, "a", dict(start=t, end=t + 700), {}, 25)
        self.assertEqual(events[0]["damage"], people["p"]["damage"])
        self.assertEqual(people["p"]["damage"], 1)
        self.assertEqual(
            self.db.db.execute(
                "SELECT COUNT(*) FROM contribution_snapshots WHERE kind='siege:mines'"
            ).fetchone()[0],
            2,
        )

    def test_mission_comparison_uses_time_of_contribution_and_identity(self):
        edge = self.t
        for t, points, name in [
            (-100, 91, "Old"),
            (100, 93, "Old"),
            (200, 0, "New"),
            (400, 55, "New"),
        ]:
            c.save_roster(self.db, roster(points, name), edge + t)

        def event(key, at, who, amount):
            return dict(
                id=key,
                createdAt=iso(edge + at),
                actorName=who,
                type="mission-contribution",
                info=dict(
                    missionId="one",
                    missionKey="scrap-drive",
                    points=amount,
                    coins=amount * 10,
                    items=[dict(amount=2)],
                ),
            )

        rows = [
            event("first", 130, "Old", 3),
            event("next", 200, "New", 4),
            event("last", 320, "New", 2),
        ]
        c.save_ledger(self.db, "a", rows, edge + 410)
        c.save_ledger(self.db, "a", rows, edge + 420)
        for t in (201, 321):
            c.snapshot(
                self.db,
                "a",
                "mission",
                dict(mission=dict(id="one", progressPoints=9)),
                edge + t,
            )
        before = self.db.db.total_changes
        result = w.report(self.db.db, "a", edge + 500, 0, 1, {}, 25)
        current = result["missions"]
        self.assertEqual(result["periods"][0]["total"], 55)
        self.assertEqual((current["total"], current["previous"]["total"]), (6, 3))
        self.assertEqual((current["coins"], current["items"]), (60, 4))
        self.assertEqual(len(current["tasks"]), 1)
        self.assertEqual(current["people"][0]["name"], "New")
        self.assertEqual(current["people"][0]["previous"], 3)
        self.assertNotIn("missionId", json.dumps(current))
        self.assertEqual(before, self.db.db.total_changes)

    def test_mission_gaps_and_ambiguous_player(self):
        c.save_roster(self.db, roster(30), self.t + 200)

        def read():
            return w.report(self.db.db, "a", self.t + 300, 0, 1, {}, 25)["missions"]

        self.assertIsNone(read()["total"])
        c.save_ledger(self.db, "a", [], self.t + 200)
        self.assertEqual(read()["total"], 0)
        self.db.db.execute("INSERT INTO contribution_aliases VALUES ('a','o','hunter')")
        c.save_ledger(
            self.db,
            "a",
            [
                dict(
                    id="a",
                    createdAt=iso(self.t + 250),
                    type="mission-contribution",
                    actorName="Hunter",
                    info=dict(points=4, missionKey="supply-run"),
                )
            ],
            self.t + 275,
        )
        result = read()
        self.assertEqual(
            (result["total"], result["unassigned"], result["people"]), (4, 4, [])
        )
        self.assertTrue(result["partial"])


class TelegramLink(unittest.IsolatedAsyncioTestCase):
    async def test_group_ownership_is_checked_for_leader(self):
        state = State(
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "temp.db"
        )
        self.addCleanup(state.db.close)
        bot = SimpleNamespace(call=AsyncMock(), chat_id=-10)
        msg = dict(chat=dict(id=-10), message_id=1, text="/link Hunter")
        msg["from"] = dict(id=11)

        async def process(update):
            with patch.object(c, "get", AsyncMock(return_value=roster())):
                await roles.chat_link(state, bot, None, {"own_clan_id": "a"}, update)

        await process(dict(message=msg))
        data = bot.call.call_args.args[1]["reply_markup"]["inline_keyboard"][0][0][
            "callback_data"
        ]
        callback = dict(id="c", message=msg, data=data)
        callback["from"] = dict(id=12)
        for status, expected in [("administrator", None), ("creator", "p")]:
            bot.call.return_value = dict(status=status)
            await process(dict(callback_query=callback))
            self.assertEqual(roles.identity(state, 11), expected)
            bot.call.assert_any_await("getChatMember", dict(chat_id=-10, user_id=12))
