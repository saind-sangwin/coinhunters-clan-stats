"""Run the Telegram bot, statistics collectors and optional Mini App."""

import asyncio
import logging
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from aiohttp import web

from . import (
    alerts,
    board_lifecycle,
    command_menu,
    condo,
    contributions,
    hq_ops,
    headquarters,
    land_limits,
    market,
    miniapp,
    pagination,
    pin_notices,
    showcase,
    siege_forecast,
    siege_messages,
    targets,
)
from .common import settings
from .service import Game, State, Telegram

LOG = logging.getLogger("coinhunters")


async def attempt(label, job):
    try:
        await job
    except Exception as exc:
        # URLs and response bodies can contain credentials.
        LOG.warning("%s failed (%s)", label, type(exc).__name__)


async def periodic(interval, job):
    while True:
        await attempt(job.__name__, job())
        await asyncio.sleep(interval)


async def poll(state, bot, game, cfg, lock):
    while True:
        try:
            updates = await bot.call(
                "getUpdates",
                dict(
                    offset=state.get("offset", 0),
                    timeout=12,
                    allowed_updates=["message", "callback_query"],
                ),
            )
            if updates:
                known = state.get("telegram_known_users", {})
                for update in updates:
                    msg = update.get("message", {})
                    user = msg.get("from", {})
                    if (
                        msg.get("chat", {}).get("id") == bot.chat_id
                        and user.get("username")
                        and not user.get("is_bot")
                    ):
                        known[str(user["id"])] = user["username"]
                    await attempt(
                        "private report", command_menu.private(state, bot, update)
                    )
                state.set_many(
                    {
                        "telegram_known_users": known,
                        "target_updates": targets.pending_updates(
                            state, updates, bot.chat_id
                        ),
                        "condo_updates": condo.pending_updates(
                            state, updates, bot.chat_id
                        ),
                        "pin_notice_cleanup": pin_notices.pending_from_updates(
                            state, updates, bot.chat_id
                        ),
                        "offset": updates[-1]["update_id"] + 1,
                    }
                )
            if state.get("target_updates"):
                async with lock:
                    await attempt(
                        "group planning", targets.process_updates(state, bot, game, cfg)
                    )
            if state.get("condo_updates"):
                await attempt("shelters", condo.process_updates(state, bot, game, cfg))
            if state.get("pin_notice_cleanup"):
                await attempt("pin notices", pin_notices.cleanup(state, bot))
        except Exception as exc:
            LOG.warning("Polling failed (%s)", type(exc).__name__)
            await asyncio.sleep(5)


async def run():
    cfg = settings()
    game = Game()
    roster = await contributions.get(game, "/clan")
    cfg.update(own_clan_id=roster["id"], own_clan_tag=roster["tag"])
    directory = Path("runtime") / sha256(roster["id"].encode()).hexdigest()[:16]
    state = State(directory / "stats.sqlite")
    state.set_many(
        dict(
            clan_name=roster.get("name", "Клан"),
            history_start=state.get("history_start", time.time()),
        )
    )
    bot, second = Telegram(cfg, state), Telegram(cfg, state, slot=2)
    runner = None
    lock = asyncio.Lock()

    async def stats():
        try:
            await contributions.collect(state, game, cfg)
            state.set("contribution_worker_error", None)
            roster = headquarters.latest(state.db, cfg["own_clan_id"], "roster")
            if roster:
                await attempt(
                    "shelter inventory",
                    hq_ops.refresh_order_inventory(state, game, roster, time.time()),
                )
        except Exception:
            state.set("contribution_worker_error", "Не удалось обновить состав клана.")
            raise

    async def sieges():
        await contributions.collect_sieges(state, game, cfg)

    async def board():
        snapshot = await game.snapshot()
        snapshot["land_limits"] = await land_limits.fetch_limits(game, snapshot)
        observed = datetime.now(timezone.utc).isoformat()
        state.set("latest", dict(at=observed, snapshot=snapshot))
        siege_forecast.observe(state, observed, snapshot, cfg)
        alerts.observe(state, snapshot, cfg)

        async def coordinate():
            hq_ops.observe(state, snapshot, cfg["own_clan_id"], time.time())
            await hq_ops.notify(state, bot, snapshot, time.time())

        await attempt("siege coordination", coordinate())
        parts = pagination.compose_messages(
            snapshot, None, datetime.now(timezone.utc).isoformat(), cfg
        )
        await attempt("pin", board_lifecycle.publish_board(bot, second, parts, state))
        async with lock:
            await attempt(
                "targets", targets.refresh_targets(state, bot, snapshot, cfg, game=game)
            )
            await attempt(
                "routes", siege_messages.refresh(state, bot, game, cfg, snapshot)
            )
        await attempt("alerts", alerts.deliver(state, bot, game, cfg))

    async def listings():
        for kind in market.TYPES:
            await attempt("market " + kind, market.refresh(state, game, kind))

    try:
        await bot.initialize()
        await second.initialize()
        await command_menu.register(bot)
        contributions.schema(state)
        if cfg["miniapp_url"]:
            runner = web.AppRunner(
                miniapp.application(state, cfg["bot_token"], game, cfg["own_clan_id"]),
                access_log=None,
            )
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", cfg["miniapp_port"]).start()
        async with asyncio.TaskGroup() as group:
            if cfg["miniapp_url"]:
                group.create_task(periodic(60, listings))
                group.create_task(showcase.worker(state.db, bot))
            group.create_task(poll(state, bot, game, cfg, lock))
            for name, job in [("stats", stats), ("siege", sieges), ("board", board)]:
                group.create_task(periodic(cfg[name + "_interval"], job))
    finally:
        if runner:
            await runner.cleanup()
        for client in (game, bot, second):
            await client.http.aclose()
        state.db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(run())
