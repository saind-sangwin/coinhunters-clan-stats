import hashlib
import hmac
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

from coinhunters import market, miniapp, command_menu
from coinhunters import showcase as shop
from coinhunters.service import State


def signature(user):
    fields = dict(auth_date=str(int(time.time())), user=json.dumps(user))
    key = hmac.digest(b"WebAppData", b"test", "sha256")
    msg = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    fields["hash"] = hmac.new(key, msg.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class Showcase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = State(
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.db"
        )
        self.db = self.state.db
        self.addCleanup(self.db.close)
        shop.init(self.db)
        self.users = {
            i: dict(id=i, username=name)
            for i, name in enumerate(["", "AlIce", "BoBBY", "CAROL", "David"], 0)
        }
        self.tg = SimpleNamespace(
            bot_username="Bot",
            cfg=dict(bot_token="test", miniapp_url="https://example.org"),
            http=None,
        )
        self.tg.call = AsyncMock(
            side_effect=lambda method, payload: (
                dict(self.users[payload["chat_id"]], type="private")
                if method == "getChat"
                else True
            )
        )
        for i in (2, 3, 4):
            shop.register(self.db, self.users[i])
        self.book = self.set_lots(["@bobby", "BoBBy", "carol", None, "david", "alice"])
        self.lot = next(iter(self.book["lots"]))
        self.bid = dict(op="create", sku="condo:circus:1", qty=3, price="16,50")
        self.offer = dict(self.bid, lot=self.lot, qty=1)

    def set_lots(self, names):
        items = [
            dict(
                id="raw" + str(i),
                price=19,
                username=n,
                condo=dict(region="circus", level=2 if i == 4 else 1),
            )
            for i, n in enumerate(names)
        ]
        self.state.set(
            "market_condo",
            dict(at=time.time(), items=market.normalize(items, "condo")),
        )
        return shop.feed(self.state)

    def run_as(self, i, **body):
        return shop.view(self.db, self.users[i], body, self.book)

    async def deliver(self):
        while await shop.deliver(self.db, self.tg):
            pass
        return [
            c.args[1] for c in self.tg.call.call_args_list if c.args[0] == "sendMessage"
        ]

    async def test_unique_recipients_and_level(self):
        row = self.run_as(1, **self.bid)["mine"][0]
        self.assertTrue(row["waiting"])
        messages = await self.deliver()
        self.assertEqual({m["chat_id"] for m in messages}, {2, 3})
        self.assertEqual(len(messages), 2)
        for part in ("@alice", "16.5 HUNT", "Цирк", "× 3"):
            self.assertIn(part, messages[0]["text"])
        self.assertEqual(self.run_as(1)["mine"][0]["sent"], 2)
        self.assertEqual(len(self.run_as(3)["bids"]), 1)
        self.assertEqual(self.run_as(3)["mine"], [])
        with self.assertRaises(ValueError):
            self.run_as(2, op="cancel", id=row["id"])
        self.run_as(1, op="cancel", id=row["id"])
        self.assertFalse(self.run_as(3)["bids"])

    async def test_counter_only_for_current_seller_no_public_leak(self):
        self.run_as(1, **self.offer)
        (msg,) = await self.deliver()
        self.assertEqual(msg["chat_id"], 2)
        self.assertIn("19 HUNT", msg["text"])
        self.assertIn("16.5 HUNT", msg["text"])
        self.assertIn("@alice", msg["text"])
        self.assertEqual(self.run_as(2)["bids"], [])
        self.assertNotIn("16.5", json.dumps(self.run_as(3)))

        self.assertEqual(len(await self.deliver()), 1)
        with self.assertRaises(ValueError):
            self.run_as(1, **self.offer)

    async def test_changed_username_cancel_and_replay(self):
        self.run_as(1, **self.offer)
        self.users[2]["username"] = "Other"
        self.assertEqual(await self.deliver(), [])
        row = self.run_as(1, **self.bid)["mine"][0]
        self.run_as(1, op="cancel", id=row["id"])
        self.assertEqual(await self.deliver(), [])

    async def test_missing_username_disabled_stale_and_invalid(self):
        for change in (
            dict(qty=True),
            dict(qty=-1),
            dict(qty=1000),
            dict(price="-1"),
            dict(price="NaN"),
            dict(price="0"),
            dict(price="1e10"),
            dict(price=[]),
            dict(sku="fake"),
            dict(lot="gone"),
        ):
            with self.assertRaises(ValueError):
                self.run_as(1, **{**self.bid, **change})
        with self.assertRaises(ValueError):
            self.run_as(2, **self.offer)
        self.run_as(2, op="alerts", enabled=False)
        self.run_as(1, **self.offer)
        self.assertEqual(await self.deliver(), [])
        self.book["times"]["condo"] -= 181
        with self.assertRaises(ValueError):
            self.run_as(3, **self.offer)
        self.run_as(1, **self.bid)
        self.assertEqual(await self.deliver(), [])
        self.book = self.set_lots([None])
        self.run_as(1, **{**self.offer, "lot": next(iter(self.book["lots"]))})
        self.assertEqual(await self.deliver(), [])

    def test_rarity_for_all_catalog_variants(self):
        from collections import Counter

        def counts(kind):
            return Counter(
                p["color"] for p in shop.PRODUCTS.values() if p["kind"] == kind
            )

        self.assertEqual(set(shop.CONDO_COLORS), set(shop.NAMES))
        self.assertEqual(counts("condo"), dict(yellow=14, green=18, blue=30, purple=8))
        for region in shop.NAMES:
            self.assertEqual(
                shop.PRODUCTS[f"condo:{region}:1"]["color"],
                shop.PRODUCTS[f"condo:{region}:2"]["color"],
            )
        self.assertEqual(
            counts("chip"), dict(common=1, uncommon=1, rare=1, epic=1, legendary=1)
        )
        self.assertEqual(
            counts("box"),
            dict(
                common=2,
                uncommon=1,
                rare=2,
                epic=3,
                legendary=2,
                wooden=1,
                silver=1,
                champion=1,
            ),
        )
        self.assertEqual(
            shop.PRODUCTS["box:dungeonSeasonChest:epic"]["color"], "silver"
        )
        self.assertEqual(
            shop.PRODUCTS["box:dungeonSeasonChest:legendary"]["color"], "epic"
        )

    async def test_catalog_and_no_private_fields(self):
        self.assertEqual(len(shop.PRODUCTS), 88)
        self.assertIn("box:pyramidChest:scarab", shop.PRODUCTS)
        self.assertIn("box:dungeonSeasonChest:wooden", shop.PRODUCTS)
        for p in shop.PRODUCTS.values():
            file = (
                p["icon"]
                .replace("/art/", "coinhunters/art/")
                .replace("/shop-icons/", "coinhunters/shop-icons/")
            )
            self.assertTrue(Path(file).is_file(), file)
        for text in ("raw0", "raw1"):
            self.assertNotIn(text, json.dumps(self.book))

    async def test_command_and_signed_shop(self):
        message = dict(
            chat=dict(type="private", id=1), text="/shop", **{"from": self.users[1]}
        )
        await command_menu.private(self.state, self.tg, dict(message=message))
        markup = self.tg.call.call_args.args[1]["reply_markup"]
        self.assertEqual(
            markup["inline_keyboard"][0][0]["web_app"]["url"],
            "https://example.org/shop/",
        )
        async with TestClient(
            TestServer(miniapp.application(self.state, "test"))
        ) as client:
            for url in [
                "/shop/",
                "/shop.js",
                "/shop.css",
                *[x["icon"] for x in shop.PRODUCTS.values()],
            ]:
                self.assertEqual((await client.get(url)).status, 200, url)
            self.assertEqual((await client.post("/shop/api", json={})).status, 401)
            headers = {"Authorization": signature(self.users[1])}
            response = await client.post("/shop/api", headers=headers, json=self.bid)
            self.assertEqual(response.status, 200)
            data = await response.json()
            self.assertEqual(len(data["products"]), 88)
            self.assertEqual(len(data["mine"]), 1)
            self.assertNotIn("raw0", str(data))
            self.assertEqual(
                (
                    await client.post(
                        "/shop/api", headers=headers, json=dict(op="unknown")
                    )
                ).status,
                400,
            )

    async def test_snapshot(self):
        rows = [
            dict(id="entry", price="3.40", username="David", chip=dict(rarity="common"))
        ]
        with patch.object(market, "get", new=AsyncMock(return_value=rows)) as get:
            await market.refresh(self.state, None, "chip")
            get.assert_awaited_once_with(None, "/market?type=chip")
        self.assertIn(
            dict(seller="David", price="3.4", sku="chip:common"),
            shop.feed(self.state)["lots"].values(),
        )
