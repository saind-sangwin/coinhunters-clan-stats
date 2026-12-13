import hashlib
import hmac
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import httpx
from aiohttp.test_utils import TestClient, TestServer

from coinhunters import (
    command_menu,
    common,
    contributions,
    land_limits,
    miniapp,
    pagination,
    targets,
)
from coinhunters.service import Game, State


class AppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        config = folder / "config.toml"
        config.write_text(
            'game_init_data="test-session"\nchat_id=-20\nbot_token="test-token"'
        )
        self.enterContext(patch.object(common, "CONFIG", config))
        self.cfg = common.settings() | dict(own_clan_id="group", own_clan_tag="TEST")
        self.state = State(folder / "db.sqlite")
        self.addCleanup(self.state.db.close)
        self.now = datetime.now(timezone.utc).isoformat()
        self.calls = []
        self.game = Game()
        await self.game.http.aclose()
        self.game.http = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.addAsyncCleanup(self.game.http.aclose)
        await contributions.collect(self.state, self.game, self.cfg)
        self.bot = SimpleNamespace(cfg=self.cfg, call=AsyncMock(), chat_id=-20)

    def respond(self, request):
        self.calls.append(
            (request.method, request.headers["Telegram-Data"], request.url.path)
        )
        event = dict(
            id="entry",
            createdAt=self.now,
            type="contribution",
            currency="coins",
            amount=120,
            actorName="Alice",
            info={},
        )
        mission = dict(
            id="job",
            key="supply-run",
            paidHunt=7,
            expiresAt=self.now,
            completedAt=self.now,
            progressPoints=10,
            requiredPoints=10,
            status="completed",
            contributors=[dict(userId="a", name="Alice", points=10)],
        )
        result = {
            "/clan": dict(
                id="group",
                name="Test & Co",
                tag="TEST",
                members=[dict(userId="a", user=dict(name="Alice"))],
            ),
            "/clan/ledger": [event],
            "/clan/mission": dict(mission=mission),
            "/lands": dict(lands=[dict(region="mines", state="free")]),
            "/land/mines/attackers": dict(region="mines", attackers=[]),
            "/land/mines/history": [],
        }[request.url.path.removeprefix("/api")]
        return httpx.Response(200, json=dict(ok=True, result=result))

    async def test_collectors_and_board(self):
        await contributions.collect_sieges(self.state, self.game, self.cfg)
        snapshot = await self.game.snapshot()
        snapshot["land_limits"] = await land_limits.fetch_limits(self.game, snapshot)
        parts = pagination.compose_messages(snapshot, None, self.now, self.cfg)
        self.assertEqual(len(parts), 2)
        self.assertEqual(self.state.get("contribution_recovery_issues"), [])
        self.assertEqual(len(self.calls), 7)
        for method, auth, path in self.calls:
            self.assertEqual((method, auth), ("GET", "test-session"))
        self.assertEqual(targets.command_region(dict(text="/target Шахты")), "mines")

    async def test_telegram(self):
        msg = dict(chat=dict(id=10, type="private"), message_id=1)
        for key, _ in command_menu.STAT_COMMANDS:
            await command_menu.private(
                self.state, self.bot, dict(message=dict(msg, text="/" + key))
            )
            method, data = self.bot.call.call_args.args
            self.assertEqual(method, "sendRichMessage")
            self.assertNotIn("test-session", str(data))
            self.assertIn("html", data["rich_message"])
        await command_menu.private(
            self.state,
            self.bot,
            dict(callback_query=dict(id="q", data="stats:coins:30", message=msg)),
        )
        method, data = self.bot.call.call_args.args
        self.assertEqual(method, "editMessageText")
        self.assertIn("120", data["rich_message"]["html"])

    def signed(self, stamp):
        fields = dict(
            auth_date=str(stamp), user=json.dumps(dict(id=11, username="Alice"))
        )
        signed = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        key = hmac.digest(b"WebAppData", b"test-token", "sha256")
        fields["hash"] = hmac.new(key, signed.encode(), hashlib.sha256).hexdigest()
        return urlencode(fields)

    async def test_miniapp(self):
        async with TestClient(
            TestServer(
                miniapp.application(self.state, "test-token", self.game, "group")
            )
        ) as client:
            for path in ["/", "/mobile_statistics.js", "/statistics_boot.js"]:
                response = await client.get(path)
                self.assertEqual(response.status, 200)
                self.assertNotIn("test-session", await response.text())
            self.assertEqual((await client.get("/config.toml")).status, 404)
            for auth in ("", "invalid", self.signed(0)):
                self.assertEqual(
                    (
                        await client.post(
                            "/api",
                            headers={"Authorization": auth},
                            json={"route": "reports"},
                        )
                    ).status,
                    401,
                )
            headers = {"Authorization": self.signed(int(time.time()))}

            async def request(route):
                return await client.post(
                    "/api", headers=headers, json=dict(route=route)
                )

            world = await (await request("world")).json()
            self.assertEqual(len(world["points"]), 46)
            self.assertNotIn("test-session", str(world))
            for url in [
                "/map-image",
                "/art/locations/bridge.png",
                "/clan_map.js",
                "/clan_map.css",
            ]:
                self.assertEqual((await client.get(url)).status, 200)
            stats = await (await request("reports")).json()
            self.assertEqual(stats["member"]["coins"], 120)
            self.assertEqual(stats["series"][0]["values"]["coins"], 120)
            self.assertNotIn("test-session", str(stats))
            plan = await (await request("huntplan")).json()
            self.assertEqual(plan["breakdown"]["rows"][0]["amount"], 7)
            self.assertEqual((await request("other")).status, 400)

    async def test_dashboard(self):
        from coinhunters import siege_forecast

        board = await self.game.snapshot()
        siege_forecast.observe(self.state, self.now, board, self.cfg)
        self.state.set("latest", dict(at=self.now, snapshot=board))
        async with TestClient(
            TestServer(
                miniapp.application(self.state, "test-token", self.game, "group")
            )
        ) as client:
            headers = {"Authorization": self.signed(int(time.time()))}

            async def query(part):
                return await client.post(
                    "/api", headers=headers, json=dict(route="hq", part=part)
                )

            response = await query("overview")
            self.assertEqual(response.status, 200)
            data = await response.json()
            self.assertEqual(len(data["points"]), 46)
            self.assertEqual(data["viewerName"], "Alice")
            self.assertEqual(data["lands"][0]["status"], "free")
            self.assertEqual((await query("plans")).status, 403)
            roster = await contributions.get(self.game, "/clan")
            roster["leaderId"] = "a"
            contributions.save_roster(self.state, roster, time.time())

            async def resolve(game, endpoint):
                self.assertEqual(endpoint, "/clan")
                return roster

            # Even an exact username match cannot grant leadership.
            self.assertEqual((await query("plans")).status, 403)
            self.state.set("hq_links", {"11": "a"})
            with patch.object(contributions, "get", resolve):
                data = await (await query("plans")).json()
            self.assertEqual(len(data["cycles"]), 4)
            self.assertIn("completed", [r["state"] for r in data["cycles"]])
            self.assertNotIn("userId", str(data))
