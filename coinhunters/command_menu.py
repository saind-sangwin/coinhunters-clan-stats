from . import contribution_rich, contributions, showcase
from . import statistics_menu as menu
from .common import MonitorError

STAT_COMMANDS = [
    ("huntplan", "Доли HUNT за задание"),
    ("menu", "Сводка клана и прогресс задания"),
    ("missions", "Вклад в задания"),
    ("sieges", "Рейтинг по урону в осадах"),
    ("treasury", "Взносы в казну"),
    ("rewards", "Полученные награды HUNT"),
    ("clanstats", "Подробная статистика за период"),
    ("start", "Открыть статистику клана"),
]
GROUP_COMMANDS = [
    ("link", "Подтвердить игровой ник для Штаба"),
    ("target", "План атаки и вклад участников"),
    ("sieges", "Рекомендации целей и маршруты осад"),
    ("condo", "Убежища участников клана"),
]


async def register(bot):
    commands = STAT_COMMANDS.copy()
    if bot.cfg.get("miniapp_url"):
        commands.insert(1, ("shop", "Витрина и заявки на покупку"))
    for scope, pairs in [
        ({"type": "all_private_chats"}, commands),
        ({"type": "chat", "chat_id": bot.chat_id}, GROUP_COMMANDS),
    ]:
        await bot.call(
            "setMyCommands",
            dict(
                scope=scope, commands=[dict(command=k, description=v) for k, v in pairs]
            ),
        )


async def private(state, bot, update):
    query = update.get("callback_query")
    message = query.get("message", {}) if query else update.get("message", {})
    chat = message.get("chat", {})
    if chat.get("type") != "private":
        return
    user = (query or message).get("from", {})
    days = 7
    mid = None
    if query:
        await bot.call("answerCallbackQuery", {"callback_query_id": query["id"]})
        parts = query.get("data", "").split(":")
        if (
            len(parts) != 3
            or parts[0] != "stats"
            or parts[2] not in {str(n) for n in menu.PERIODS}
        ):
            return
        metric, days, mid = parts[1], int(parts[2]), message["message_id"]
        if metric not in (*menu.METRICS, "overview", "plan"):
            return
    else:
        words = message.get("text", "").split()
        if not words:
            return
        cmd = words[0].lower().split("@")[0]
        if cmd == "/shop":
            if not bot.cfg.get("miniapp_url"):
                return await bot.call(
                    "sendMessage",
                    dict(chat_id=chat["id"], text="Витрина ещё не настроена."),
                )
            showcase.register(state.db, user)
            return await bot.call(
                "sendMessage",
                dict(
                    chat_id=chat["id"],
                    text=showcase.INTRO,
                    reply_markup=showcase.keyboard(bot),
                ),
            )
        if cmd == "/clanstats":
            arg = words[1].lower() if len(words) > 1 else "7"
            if arg == "all":
                days = 0
            elif arg.isdecimal() and len(arg) <= 3 and 1 <= int(arg) <= 365:
                days = int(arg)
            else:
                return await bot.call(
                    "sendMessage",
                    dict(
                        chat_id=chat["id"],
                        text="Укажите период от 1 до 365 дней или all. Например, /clanstats 30",
                    ),
                )
            data = contributions.report(state, days, data_only=True)
            for html in contribution_rich.render(data, bot.cfg):
                await bot.call(
                    "sendRichMessage",
                    dict(
                        chat_id=chat["id"],
                        rich_message={"html": html, "skip_entity_detection": True},
                    ),
                )
            return
        metric = {
            "/missions": "missions",
            "/treasury": "coins",
            "/sieges": "damage",
            "/rewards": "hunt",
            "/huntplan": "plan",
        }.get(cmd, "overview")
    try:
        data = menu.summary(state, user, days, metric == "plan")
    except MonitorError:
        return await bot.call(
            "sendMessage",
            dict(
                chat_id=chat["id"],
                text="История ещё собирается. Повторите /menu через несколько минут.",
            ),
        )
    await menu.publish(bot, chat["id"], data, metric, days, mid)
