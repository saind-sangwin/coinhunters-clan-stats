import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.parse import parse_qsl

from aiohttp import web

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

    if not isinstance(user, dict):
        raise ValueError
    return user


def application(state, token):
    app = web.Application(client_max_size=8192)

    async def api(request):
        try:
            user = identity(request.headers.get("Authorization", ""), token)
        except (KeyError, ValueError, TypeError, UnicodeError):
            raise web.HTTPUnauthorized()
        try:
            body = await request.json()
        except ValueError:
            raise web.HTTPBadRequest()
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
                Path(__file__).with_name(name), headers={"Cache-Control": "no-cache"}
            )

        return file

    app.router.add_get("/", serve("miniapp.html"))
    for name in ("mobile_statistics.js", "statistics_boot.js"):
        app.router.add_get("/" + name, serve(name))
    return app
