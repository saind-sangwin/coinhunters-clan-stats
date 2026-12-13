"""Informational marketplace. Only reads the shared game snapshots."""

import asyncio
import hashlib
import logging
import re
import time
from decimal import Decimal

from . import market
from .common import MonitorError
from .render import NAMES

LOG = logging.getLogger("coinhunters")
LIFETIME = 7 * 86400
FRESH = 180
INTRO = (
    "Витрина CoinHunters\n\nСмотрите рынок, оставляйте заявки на покупку и предлагайте свою цену. "
    "Сделки проходят только в игре.\n\nДля уведомлений продавцу нужен такой же @username, как в игре. "
    "Отключить уведомления можно в разделе «Мои заявки»."
)


def keyboard(telegram):
    url = telegram.cfg["miniapp_url"].rstrip("/") + "/shop/"
    return {"inline_keyboard": [[dict(text="🛍 Витрина", web_app=dict(url=url))]]}


def handle(name):
    return (
        name.removeprefix("@").lower()
        if isinstance(name, str) and re.fullmatch(r"@?[A-Za-z0-9_]{1,32}", name)
        else ""
    )


# CoinHunters groups regions by colour, independently of the condo level.
# Keep the entire catalog filterable even when a region has no listings.
CONDO_REGIONS = {
    "yellow": "survivor-camp supply-barn circus haystack-field fuel-depot bulldozer-yard ufo",
    "green": "checkpoint-charlie fuel muddy-patch swampy-ground ruined-house sos-shelter wrecked-house robbed-truck stadion",
    "blue": "water-plant abandoned-checkpoint helipad soon-airdrop bay pirates west-lighthouse radiostation cemetery mines metro-1 containers titanium-plant nuclear-power-plant military-plant",
    "purple": "las-vegas volcano highway bridge",
}
CONDO_COLORS = {
    region: color
    for color, regions in CONDO_REGIONS.items()
    for region in regions.split()
}


def catalog():
    out = {}

    def add(kind, key, label, path, color):
        out[kind + ":" + key] = dict(kind=kind, label=label, icon=path, color=color)

    for region, name in sorted(NAMES.items(), key=lambda x: x[1]):
        for level in (1, 2):
            add(
                "condo",
                f"{region}:{level}",
                f"{name} · ур. {level}",
                f"/art/locations/{region}.png",
                CONDO_COLORS.get(region, "other"),
            )
    for rarity, name in zip(
        ("common", "uncommon", "rare", "epic", "legendary"),
        ("Обычный", "Необычный", "Редкий", "Эпический", "Легендарный"),
    ):
        add(
            "chip",
            rarity,
            name + " чип",
            f"/art/raid-items/item_ai-chip_{rarity}.png",
            rarity,
        )
        add(
            "box",
            "jewelBox:" + rarity,
            "Шкатулка · " + market.RARITIES[rarity].lower(),
            f"/art/raid-items/item_jewel-box-{rarity}_{rarity}.png",
            rarity,
        )
    # The island API's tier codes differ from the chest names in the game.
    for tier, (file, rarity) in {
        "wooden": ("wooden", "wooden"),
        "epic": ("common", "silver"),
        "legendary": ("epic", "epic"),
        "champion": ("champion", "champion"),
    }.items():
        add(
            "box",
            "dungeonSeasonChest:" + tier,
            market.CHESTS[tier] + " сундук острова",
            f"/shop-icons/{file}.png",
            rarity,
        )
    for tier, rarity in {
        "grey": "common",
        "scarab": "rare",
        "anubis": "epic",
        "pharaoh": "legendary",
    }.items():
        add(
            "box",
            "pyramidChest:" + tier,
            "Пирамиды · " + market.PYRAMIDS[tier],
            f"/art/raid-items/item_pyramid-chest-{tier}_{rarity}.png",
            rarity,
        )
    return out


PRODUCTS = catalog()


def feed(state):
    """Send only product, price and seller. Use an opaque listing key."""
    lots, times = {}, {}
    for kind in market.TYPES:
        snapshot = state.get("market_" + kind, {})
        times[kind] = int(snapshot.get("at", 0))
        for item in snapshot.get("items", []):
            sku = kind + ":" + item["group"]
            if kind == "condo":
                sku += ":" + str(item.get("level", 1))
            if sku not in PRODUCTS:
                continue
            seller = (item.get("seller") or "")[:64]
            token = hashlib.sha256(
                repr((sku, item["id"], seller, item["price"])).encode()
            ).hexdigest()[:32]
            lots[token] = dict(sku=sku, seller=seller, price=item["price"])
    return dict(times=times, lots=lots)


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS shop_users(
      uid INTEGER PRIMARY KEY, login TEXT COLLATE NOCASE, enabled INTEGER NOT NULL DEFAULT 1);
    CREATE UNIQUE INDEX IF NOT EXISTS shop_login ON shop_users(login) WHERE login IS NOT NULL;
    CREATE TABLE IF NOT EXISTS shop_orders(
      id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL, sku TEXT NOT NULL,
      price TEXT NOT NULL, qty INTEGER NOT NULL, lot TEXT NOT NULL, seller TEXT, ask TEXT,
      created INTEGER NOT NULL, closed INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS shop_owner ON shop_orders(uid,created);
    CREATE TABLE IF NOT EXISTS shop_notices(
      oid INTEGER, recipient INTEGER, login TEXT, status TEXT, PRIMARY KEY(oid,recipient));
    UPDATE shop_notices SET status='unknown' WHERE status='sending';
    """)


def register(db, user):
    uid, name = user["id"], handle(user.get("username")) or None
    old = db.execute("SELECT login FROM shop_users WHERE uid=?", (uid,)).fetchone()
    if old == (name,):
        return
    with db:
        if name:
            db.execute(
                "UPDATE shop_users SET login=NULL WHERE login=? AND uid<>?", (name, uid)
            )
        db.execute(
            "INSERT INTO shop_users(uid,login) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET login=excluded.login",
            (uid, name),
        )


def create(db, user, body, book, now):
    uid, login = user["id"], handle(user.get("username"))
    if not login:
        raise ValueError("Укажите username в Telegram и заново откройте витрину.")
    sku, lot, qty = body.get("sku"), body.get("lot", ""), body.get("qty", 1)
    amount = body.get("price")
    if not isinstance(sku, str) or sku not in PRODUCTS or not isinstance(lot, str):
        raise ValueError("Выберите предмет из списка.")
    if type(qty) is not int or not 1 <= qty <= 999 or (lot and qty != 1):
        raise ValueError("Количество должно быть от 1 до 999.")
    if not isinstance(amount, str) or not re.fullmatch(
        r"[0-9]{1,9}(?:[.,][0-9]{1,8})?", amount
    ):
        raise ValueError("Укажите цену в HUNT, до 8 знаков после запятой.")
    if Decimal(amount.replace(",", ".")) <= 0:
        raise ValueError("Цена должна быть больше нуля.")
    amount = market.money(amount.replace(",", "."))
    kind = PRODUCTS[sku]["kind"]
    recent = 0 <= now - book["times"][kind] <= FRESH
    matches = {k: v for k, v in book["lots"].items() if v["sku"] == sku and recent}
    target = matches.get(lot)
    if lot:
        if not target:
            raise ValueError("Лот изменился или данные устарели. Обновите рынок.")
        if handle(target["seller"]) == login:
            raise ValueError("Это ваш лот.")
        if Decimal(amount) == Decimal(target["price"]):
            raise ValueError("Ваша цена совпадает с ценой продавца.")
        matches = {lot: target}
    if db.execute(
        "SELECT 1 FROM shop_orders WHERE uid=? AND sku=? AND lot=? AND closed=0 AND created>?",
        (uid, sku, lot, now - LIFETIME),
    ).fetchone():
        raise ValueError("Такая заявка уже есть. Сначала снимите её в «Моих заявках».")
    if (
        db.execute(
            "SELECT count(*) FROM shop_orders WHERE uid=? AND created>?",
            (uid, now - 3600),
        ).fetchone()[0]
        >= 15
    ):
        raise ValueError("Можно создать до 15 заявок в час. Повторите позже.")
    names = {handle(i["seller"]) for i in matches.values()} - {"", login}
    with db:
        oid = db.execute(
            "INSERT INTO shop_orders(uid,sku,price,qty,lot,seller,ask,created) VALUES(?,?,?,?,?,?,?,?)",
            (
                uid,
                sku,
                amount,
                qty,
                lot,
                target and target["seller"],
                target and target["price"],
                now,
            ),
        ).lastrowid
        for name in names:
            db.execute(
                """INSERT INTO shop_notices SELECT ?,uid,login,'pending' FROM shop_users
                          WHERE login=? AND uid<>? AND enabled=1 AND NOT EXISTS (
                            SELECT 1 FROM shop_notices n JOIN shop_orders o ON n.oid=o.id
                            WHERE n.recipient=shop_users.uid AND o.uid=? AND o.sku=? AND o.lot=? AND o.created>?
                          )""",
                (oid, name, uid, uid, sku, lot, now - 600),
            )
    return oid


def view(db, user, body, book):
    now = int(time.time())
    uid = user["id"]
    register(db, user)
    op = body.get("op", "read")
    created = None
    if op == "create":
        created = create(db, user, body, book, now)
    elif op == "cancel":
        key = body.get("id")
        if type(key) is not int or not 0 < key < 2**63:
            raise ValueError("Выберите свою заявку.")
        with db:
            if not db.execute(
                "UPDATE shop_orders SET closed=1 WHERE id=? AND uid=? AND closed=0",
                (key, uid),
            ).rowcount:
                raise ValueError("Заявка не найдена.")
    elif op == "alerts" and type(body.get("enabled")) is bool:
        with db:
            db.execute(
                "UPDATE shop_users SET enabled=? WHERE uid=?", (body["enabled"], uid)
            )
    elif op != "read":
        raise ValueError("Неизвестное действие.")
    mine, bids = [], []
    rows = db.execute(
        """SELECT o.id,o.uid,o.sku,o.price,o.qty,o.lot,o.seller,o.ask,o.created,u.login
        FROM shop_orders o JOIN shop_users u ON u.uid=o.uid
        WHERE closed=0 AND created>? AND (o.uid=? OR (lot='' AND u.login IS NOT NULL))
        ORDER BY o.id DESC""",
        (now - LIFETIME, uid),
    )
    for key, owner, sku, price, qty, lot, seller, ask, at, login in rows:
        row = dict(sku=sku, price=price, qty=qty, login=login, at=at)
        if owner == uid:
            statuses = [
                s
                for (s,) in db.execute(
                    "SELECT status FROM shop_notices WHERE oid=?", (key,)
                )
            ]
            mine.append(
                dict(
                    row,
                    id=key,
                    lot=lot,
                    seller=seller,
                    ask=ask,
                    sent=statuses.count("sent"),
                    waiting=any(s in ("pending", "sending") for s in statuses),
                )
            )
        if not lot and login and len(bids) < 500:
            bids.append(row)
    enabled = db.execute(
        "SELECT enabled FROM shop_users WHERE uid=?", (uid,)
    ).fetchone()[0]
    return dict(
        **book,
        products=PRODUCTS,
        login=handle(user.get("username")),
        enabled=bool(enabled),
        mine=mine,
        bids=bids,
        now=now,
        created=created,
        fresh=FRESH,
    )


async def deliver(db, tg):
    row = db.execute("""SELECT n.oid,n.recipient,n.login,o.sku,o.price,o.qty,o.lot,o.ask,u.login,o.uid
         FROM shop_notices n JOIN shop_orders o ON n.oid=o.id JOIN shop_users u ON o.uid=u.uid
         WHERE n.status='pending' ORDER BY n.oid LIMIT 1""").fetchone()
    if not row:
        return False
    oid, recipient, name, sku, amount, qty, lot, ask, buyer, author = row

    def mark(status):
        with db:
            db.execute(
                "UPDATE shop_notices SET status=? WHERE oid=? AND recipient=?",
                (status, oid, recipient),
            )

    def current():
        return (
            buyer
            and db.execute(
                """SELECT 1 FROM shop_users s, shop_orders o, shop_users b
            WHERE o.id=? AND o.closed=0 AND o.created>? AND s.uid=? AND s.login=? AND s.enabled=1
            AND b.uid=o.uid AND b.login=?""",
                (oid, time.time() - 3600, recipient, name, buyer),
            ).fetchone()
        )

    mark("sending")
    try:
        if not current():
            mark("skipped")
            return True
        for uid, login in ((recipient, name), (author, buyer)):
            chat = await tg.call("getChat", dict(chat_id=uid))
            if (
                chat.get("id") != uid
                or chat.get("type") != "private"
                or handle(chat.get("username")) != login
            ):
                mark("skipped")
                return True
        if not current():
            mark("skipped")
            return True
        label = PRODUCTS[sku]["label"]
        text = (
            f"Встречное предложение от @{buyer}\n{label}\nВаша цена {ask} HUNT · предлагают {amount} HUNT"
            if lot
            else f"@{buyer} хочет купить\n{label} × {qty}\nПо {amount} HUNT за штуку"
        )
        await tg.call(
            "sendMessage",
            dict(
                chat_id=recipient,
                text=text + "\n\nСделка проходит в игре.",
                reply_markup=keyboard(tg),
            ),
        )
        mark("sent")
    except MonitorError as exc:
        mark("failed")
        if getattr(exc, "retry_after", 0):
            await asyncio.sleep(min(120, exc.retry_after))
    return True


async def worker(db, tg):
    cleanup = 0
    while True:
        try:
            if time.monotonic() >= cleanup:
                cleanup = time.monotonic() + 3600
                with db:
                    db.execute(
                        "DELETE FROM shop_notices WHERE oid IN (SELECT id FROM shop_orders WHERE created<?)",
                        (time.time() - LIFETIME,),
                    )
                    db.execute(
                        "DELETE FROM shop_orders WHERE created<?",
                        (time.time() - LIFETIME,),
                    )
            await asyncio.sleep(0.3 if await deliver(db, tg) else 3)
        except Exception:
            LOG.warning("shop_delivery_error")
            await asyncio.sleep(5)
