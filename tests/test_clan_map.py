import asyncio
import time
import unittest
from unittest.mock import AsyncMock, patch

from coinhunters import clan_map as cm
from coinhunters.common import MonitorError


def roster(clan="one"):
    return dict(
        id=clan,
        tag="Tag",
        name="Example",
        members=[
            dict(
                userId="internal" + str(i),
                user=dict(
                    name=name, currentRegion=region, telegramPhotoUrl="sensitive"
                ),
            )
            for i, (name, region) in enumerate(
                [("Bob", "mines"), ("Ann", "mines"), ("Jo", "new")]
            )
        ],
    )


def inventory():
    return dict(
        clan_id="one",
        complete=True,
        attempted_at=time.time() - 900,
        members={
            "internal" + str(i): dict(
                name=name,
                status="ok",
                shelters=[
                    dict(id=f"apt-{i}-{j}", region="mines", level=2)
                    for j in range(count)
                ],
            )
            for i, (name, count) in enumerate([("Bob", 2), ("Ann", 1), ("Jo", 0)])
        },
    )


class WorldTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.resolve = AsyncMock(return_value=(None, roster()))
        self.world = cm.ClanMap()
        self.addAsyncCleanup(self.world.close)

    async def test_grouped_counts_projection_and_coalescing(self):
        a, b = await asyncio.gather(
            *(
                self.world.query("one", self.resolve, {"layer": "people"})
                for _ in range(2)
            )
        )
        self.assertEqual(a, b)
        self.resolve.assert_awaited_once()
        self.assertEqual(len(a["points"]), 46)
        self.assertEqual(
            next(p for p in a["points"] if p["id"] == "mines")["people"], ["Ann", "Bob"]
        )
        for point in a["points"]:
            self.assertTrue(0 < point["x"] < 100 and 0 < point["y"] < 100)
        self.assertEqual(a["unplaced"], ["Jo"])
        self.assertNotIn("sensitive", str(a))
        self.assertNotIn("internal", str(a))
        with self.assertRaises(MonitorError):
            await self.world.query("two", self.resolve, {})

    async def test_chance_is_already_percent(self):
        detail = dict(
            name="mines",
            drop=[
                dict(iconName="gear", type="epic", chance=0.25),
                dict(iconName="pizza-slice", type="common", chance=75),
            ],
        )
        with patch.object(cm.contributions, "get", return_value=detail) as api:
            r = await self.world.query(
                "one", self.resolve, dict(layer="loot", region="mines")
            )
            self.assertEqual([i["chance"] for i in r["items"]], [75, 0.25])
            self.assertEqual(r["items"][0]["name"], "Пицца")
            self.assertTrue(all(i["image"] for i in r["items"]))
            with self.assertRaises(ValueError):
                await self.world.query(
                    "one", self.resolve, dict(layer="loot", region="../clan")
                )
            api.assert_awaited_once_with(None, "/map/mines")

    async def test_condo_counts_not_shares_or_ids(self):
        with patch.object(cm.shelters, "collect_shelters", return_value=inventory()):
            r = await self.world.query("one", self.resolve, dict(layer="homes"))
            self.assertEqual(r["homes"]["mines"], [("Bob", 2), ("Ann", 1)])
            self.assertEqual(r["total"], 3)
            self.assertNotIn("apt-", str(r))

    async def test_partial_refresh_preserves_previous_complete_summary(self):
        self.world.seed = lambda _: inventory()
        partial = {**inventory(), "complete": False}
        with patch.object(cm.shelters, "collect_shelters", return_value=partial):
            result = await self.world.query("one", self.resolve, dict(layer="homes"))
            self.assertTrue(result["stale"])
            self.assertEqual(result["total"], 3)

    async def test_slow_inventory_does_not_block_positions(self):
        event = asyncio.Event()

        async def slow(*args, **kwargs):
            await event.wait()
            return inventory()

        with patch.object(cm.shelters, "collect_shelters", side_effect=slow) as get:
            body = dict(layer="homes")
            self.assertTrue(
                (await self.world.query("one", self.resolve, body))["pending"]
            )
            self.assertTrue(
                (await self.world.query("one", self.resolve, body))["pending"]
            )
            self.assertIn("points", await self.world.query("one", self.resolve, {}))
            event.set()
            await self.world.jobs["one"]
            self.assertEqual(
                (await self.world.query("one", self.resolve, body))["total"], 3
            )
            get.assert_awaited_once()

    async def test_positions_use_normal_collector_and_last_observation(self):
        from types import SimpleNamespace
        import sqlite3

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        state = SimpleNamespace(db=db)
        cm.contributions.schema(state)
        now = int(time.time())
        cm.contributions.save_roster(state, roster(), now - 500)
        cm.contributions.save_roster(state, roster(), now - 10)
        cm.contributions.save_roster(state, roster("two"), now - 12)
        self.world.state = state
        a = await self.world.query("one", self.resolve, {})
        b = await self.world.query("two", self.resolve, {})
        self.assertEqual(a["at"], now - 10)
        self.assertEqual(b["at"], now - 12)
        self.resolve.assert_not_awaited()

    async def test_shared_position_refresh_floor(self):
        from types import SimpleNamespace
        import sqlite3

        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        state = SimpleNamespace(db=db)
        cm.contributions.schema(state)
        cm.contributions.save_roster(state, roster(), time.time() - 400)
        self.world.state = state
        with patch.object(cm, "time", wraps=time) as clock:
            clock.monotonic.return_value = 100
            await self.world.query("one", self.resolve, {})
            clock.monotonic.return_value = 159.99
            await self.world.query("one", self.resolve, {})
            self.resolve.assert_awaited_once()
            clock.monotonic.return_value = 160
            await asyncio.gather(
                *(self.world.query("one", self.resolve, {}) for _ in range(8))
            )
            self.assertEqual(self.resolve.await_count, 2)
