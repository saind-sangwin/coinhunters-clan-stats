"""On-demand shelter inventory. Reads game data; publishes a separate chat reply."""

import re
from collections import Counter, defaultdict
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from .common import MonitorError
from .location_icons import location_html, read_location_emojis
from .render import NAMES
from .shelters import condo_level, condo_shares

COMMAND = re.compile(r"^/condo(?:@([A-Za-z0-9_]+))?(?:\s|$)", re.I)


def pending_updates(state, updates, chat_id):
    pending = {u["update_id"]: u for u in state.get("condo_updates", [])}
    for update in updates:
        message = update.get("message", {})
        if (
            message.get("chat", {}).get("id") == chat_id
            and not message.get("from", {}).get("is_bot")
            and COMMAND.match(message.get("text", ""))
        ):
            pending[update["update_id"]] = update
    return sorted(pending.values(), key=lambda u: u["update_id"])


def summarize(inventory):
    if not inventory or not inventory.get("complete"):
        raise MonitorError("Incomplete shelter inventory.")
    rows, members, seen = defaultdict(list), [], set()
    for index, member in enumerate(inventory["members"].values(), 1):
        if member.get("status") != "ok" or not isinstance(member.get("shelters"), list):
            raise MonitorError("Incomplete member inventory.")
        name = member.get("name") or f"Охотник без имени №{index}"
        counts = Counter()
        levels = Counter()
        for shelter in member["shelters"]:
            if shelter["id"] in seen:
                raise MonitorError("Duplicate shelter in inventory.")
            seen.add(shelter["id"])
            counts[shelter["region"]] += 1
            levels[condo_level(shelter)] += 1
        members.append(
            {
                "name": name,
                "total": sum(counts.values()),
                "locations": dict(counts),
                "l1": levels[1],
                "l2": levels[2],
                "shares": levels[1] + 2 * levels[2],
            }
        )
        for region, count in counts.items():
            rows[region].append((name, count))
    members.sort(key=lambda m: (-m["total"], m["name"].casefold()))
    ordered = sorted(rows, key=lambda r: (-sum(n for _, n in rows[r]), NAMES.get(r, r)))
    return {
        "total": len(seen),
        "members": members,
        "rows": [
            {
                "region": r,
                "total": sum(n for _, n in rows[r]),
                "owners": sorted(
                    rows[r], key=lambda item: (-item[1], item[0].casefold())
                ),
            }
            for r in ordered
        ],
    }


def render_pages(inventory, cfg, mapping=None):
    summary = summarize(inventory)
    if mapping is None:
        mapping = (
            read_location_emojis()
            if cfg.get("custom_emojis", True) and cfg.get("location_emojis", True)
            else {}
        )
    at = datetime.fromtimestamp(
        inventory["attempted_at"], ZoneInfo(cfg.get("timezone", "UTC"))
    )
    header = (
        f"<h2>Убежища клана · {escape(inventory.get('clan_tag', ''))}</h2>"
        f"<p><b>{summary['total']} убежищ · {len(summary['rows'])} видов локаций"
        f" · {len(summary['members'])} участников</b><br>"
        f"Данные на {at:%d.%m.%Y %H:%M %Z}</p>"
    )
    table = "<table bordered striped compact><tr><th>Локация</th><th>Всего</th><th>Участники</th></tr>"
    pages, body, emoji_count = [], "", 0

    def flush():
        nonlocal body, emoji_count
        if body:
            pages.append(header + table + body + "</table>")
            body, emoji_count = "", 0

    for row in summary["rows"]:
        region = row["region"]
        name = escape(NAMES.get(region, region))
        emoji = location_html(region, mapping)
        icon = f"{emoji} {name}" if emoji else name
        owners = "<br>".join(
            f"{escape(name)} × {count}" for name, count in row["owners"]
        )
        assets = [
            s
            for m in inventory["members"].values()
            for s in m["shelters"]
            if s["region"] == region
        ]
        owners += f"<br>L1: {sum(condo_level(s) == 1 for s in assets)} · L2: {sum(condo_level(s) == 2 for s in assets)} · долей/ударов: {condo_shares(assets)}"
        line = f'<tr><td align="center">{icon}</td><td align="center"><b>{row["total"]}</b></td><td>{owners}</td></tr>'
        cost = line.count("<tg-emoji ")
        if body and (
            len((header + table + body + line).encode("utf-8")) > 12000
            or emoji_count + cost > 90
        ):
            flush()
        body += line
        emoji_count += cost
    flush()
    totals = "<h3>Итого по участникам</h3><table bordered striped compact><tr><th>Участник</th><th>L1 / L2</th><th>Удары / налоговые доли</th></tr>"
    totals += "".join(
        f"<tr><td>{escape(m['name'])}</td><td>{m['l1']} / {m['l2']}</td><td>{m['shares']}</td></tr>"
        for m in summary["members"]
    )
    totals += "</table><p><i>L1 — один удар и одна налоговая доля; L2 — два удара и две доли. Доход в монетах рассчитывает игра.</i></p>"
    if pages and len((pages[-1] + totals).encode("utf-8")) <= 12000:
        pages[-1] += totals
    else:
        pages.append(header + totals)
    return pages


async def process_updates(state, telegram, game, cfg):
    from .members import refresh_roster

    for update in state.get("condo_updates", []):
        uid, message = update["update_id"], update["message"]
        match = COMMAND.match(message.get("text", ""))
        addressed = match and (
            not match.group(1)
            or match.group(1).lower() == str(telegram.bot_username).lower()
        )
        if (
            addressed
            and message.get("chat", {}).get("id") == telegram.chat_id
            and uid > state.get("condo_handled_through", -1)
        ):
            try:
                await refresh_roster(state, game, cfg, force=True)
                pages = render_pages(state.get("clan_shelters"), cfg)
            except MonitorError:
                pages = None
            # Persist before any send: an uncertain Telegram response must not
            # replay a whole report after a restart. A new command is a new request.
            state.set("condo_handled_through", uid)
            try:
                reply = {
                    "chat_id": telegram.chat_id,
                    "reply_parameters": {"message_id": message["message_id"]},
                }
                if pages is None:
                    await telegram.call(
                        "sendMessage",
                        {
                            **reply,
                            "text": "Не удалось получить полный список убежищ. Повторите /condo позже.",
                        },
                    )
                else:
                    receipt = {
                        "chat_id": telegram.chat_id,
                        "command_message_id": message["message_id"],
                        "message_ids": [],
                        "pages": pages,
                    }
                    state.set("condo_last_report", receipt)
                    for page in pages:
                        sent = await telegram.call(
                            "sendRichMessage",
                            {
                                **reply,
                                "rich_message": {
                                    "html": page,
                                    "skip_entity_detection": True,
                                },
                            },
                        )
                        if (
                            isinstance(sent, dict)
                            and type(sent.get("message_id")) is int
                        ):
                            receipt["message_ids"].append(sent["message_id"])
                            state.set("condo_last_report", receipt)
            except MonitorError:
                import logging

                logging.getLogger("coinhunters").warning(
                    "condo_publish_failed; new command required"
                )
        state.set(
            "condo_updates",
            [u for u in state.get("condo_updates", []) if u["update_id"] != uid],
        )
