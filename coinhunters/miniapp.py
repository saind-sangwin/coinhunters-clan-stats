import hashlib
import asyncio
import hmac
import json
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

from . import clan_map, contributions, headquarters, showcase
from .common import MonitorError
from .statistics_menu import PERIODS, summary


def identity(raw, token):
    pairs = parse_qsl(raw, strict_parsing=True, max_num_fields=30)
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    digest = fields.pop("hash")
    message = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    key = hmac.digest(b"WebAppData", token.encode(), "sha256")
    expected = hmac.new(key, message.encode(), hashlib.sha256).hexdigest()
    if (
        not hmac.compare_digest(expected, digest)
        or not -30 <= time.time() - int(fields["auth_date"]) <= 3600
    ):
        raise ValueError
    user = json.loads(fields["user"])

    if (
        not isinstance(user, dict)
        or type(user.get("id")) is not int
        or user["id"] <= 0
        or user.get("is_bot")
        or not isinstance(user.get("username", ""), str)
    ):
        raise ValueError
    return user


def application(state, token, game=None, clan=None):
    app = web.Application(client_max_size=8192)
    world = clan_map.ClanMap(state=state, seed=lambda _: state.get("clan_shelters"))
    app.on_cleanup.append(world.close)
    showcase.init(state.db)
    hq = headquarters.Headquarters(state, game, world)

    def signed(request):
        try:
            return identity(request.headers.get("Authorization", ""), token)
        except (KeyError, ValueError, TypeError, UnicodeError, OverflowError):
            raise web.HTTPUnauthorized()

    async def shop(request):
        user = signed(request)
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest()
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        headers = {"Cache-Control": "private, no-store", "Vary": "Authorization"}
        try:
            value = showcase.view(state.db, user, body, showcase.feed(state))
        except ValueError as exc:
            return web.json_response(dict(error=str(exc)), status=400, headers=headers)
        return web.json_response(value, headers=headers)

    async def resolve():
        return game, await contributions.get(game, "/clan")

    async def api(request):
        user = signed(request)
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest()
        if isinstance(body, dict) and body.get("route") in ("world", "hq"):
            if not game or not clan:
                raise web.HTTPServiceUnavailable()
            try:
                if body["route"] == "hq":
                    result = await hq.query(clan, user, body, resolve)
                else:
                    result = await world.query(clan, resolve, body)
            except ValueError:
                raise web.HTTPBadRequest()
            except (
                MonitorError,
                KeyError,
                TypeError,
                AttributeError,
                OSError,
                asyncio.TimeoutError,
            ):
                raise web.HTTPServiceUnavailable()
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        if not isinstance(body, dict) or body.get("route") not in (
            "reports",
            "huntplan",
        ):
            raise web.HTTPBadRequest()
        days = body.get("days", 7)
        if type(days) is not int or days not in PERIODS:
            raise web.HTTPBadRequest()
        try:
            result = summary(state, user, days, body["route"] == "huntplan")
        except MonitorError:
            raise web.HTTPServiceUnavailable()
        result["viewer"] = True
        if stats := result.get("stats"):
            stats["error"] = bool(stats["error"])
            stats["statuses"] = [
                [src, first, last, bool(err), gaps]
                for src, first, last, err, gaps in stats["statuses"]
            ]
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    app.router.add_post("/api", api)

    def serve(name):
        async def file(request):
            return web.FileResponse(
                Path(__file__).parent / name, headers={"Cache-Control": "no-cache"}
            )

        return file

    app.router.add_get("/", serve("miniapp.html"))
    app.router.add_get("/map-image", serve("map.webp"))
    app.router.add_get("/shop/", serve("shop.html"))
    app.router.add_get("/shop", serve("shop.html"))
    app.router.add_post("/shop/api", shop)
    for path in ("art/locations", "art/raid-items", "shop-icons"):
        for asset in (Path(__file__).parent / path).glob("*.png"):
            app.router.add_get(
                "/" + path + "/" + asset.name, serve(path + "/" + asset.name)
            )
    for name in (
        "headquarters.js",
        "headquarters.css",
        "shop.css",
        "shop.js",
        "mobile_statistics.js",
        "statistics_boot.js",
        "clan_map.js",
        "clan_map.css",
    ):
        app.router.add_get("/" + name, serve(name))
    return app
