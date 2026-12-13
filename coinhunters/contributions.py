"""Read-only clan contribution collection; history belongs to each instance's SQLite."""

import json
import time
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from .common import GAME_API, MonitorError, load_auth
from .members import roster_names


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def schema(state):
    state.db.executescript("""
        CREATE TABLE IF NOT EXISTS contribution_events (
            clan TEXT, id TEXT, at REAL NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(clan,id));
        CREATE INDEX IF NOT EXISTS contribution_events_time ON contribution_events(clan,at);
        CREATE TABLE IF NOT EXISTS contribution_snapshots (
            clan TEXT, kind TEXT, at REAL, payload TEXT NOT NULL,
            PRIMARY KEY(clan,kind,at));
        CREATE TABLE IF NOT EXISTS contribution_aliases (
            clan TEXT, user_id TEXT, name TEXT, PRIMARY KEY(clan,user_id,name));
        CREATE TABLE IF NOT EXISTS contribution_sieges (
            clan TEXT, region TEXT, starts REAL, ends REAL, user_id TEXT,
            name TEXT, damage INTEGER, hits INTEGER, observed REAL,
            PRIMARY KEY(clan,region,starts,user_id));
        CREATE TABLE IF NOT EXISTS contribution_health (
            clan TEXT, source TEXT, first REAL, last REAL, error TEXT,
            gaps INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(clan,source));
    """)


def health(state, clan, source, now, error=None, gap=0):
    if source in ("mission", "ledger", "roster") and not error:
        last = state.db.execute(
            "SELECT last FROM contribution_health WHERE clan=? AND source=?",
            (clan, source),
        ).fetchone()
        if last and last[0] and (gap or now - last[0] > 600):
            # Only the affected mission windows should carry a collection warning.
            snapshot(state, clan, source + "_gap", {"start": last[0], "end": now}, now)
    state.db.execute(
        """
        INSERT INTO contribution_health VALUES (?,?,?,?,?,?)
        ON CONFLICT(clan,source) DO UPDATE SET
        last=CASE WHEN excluded.error IS NULL THEN excluded.last ELSE last END,
        error=excluded.error, gaps=gaps+excluded.gaps
    """,
        (
            clan,
            source,
            now if error is None else None,
            now if error is None else None,
            error,
            gap,
        ),
    )
    state.db.execute(
        """UPDATE contribution_health SET first=?
        WHERE clan=? AND source=? AND first IS NULL AND error IS NULL""",
        (now, clan, source),
    )


def snapshot(state, clan, kind, value, now):
    payload = dumps(value)
    previous = state.db.execute(
        """SELECT payload FROM contribution_snapshots
        WHERE clan=? AND kind=? ORDER BY at DESC LIMIT 1""",
        (clan, kind),
    ).fetchone()
    if not previous or previous[0] != payload:
        state.db.execute(
            "INSERT OR REPLACE INTO contribution_snapshots VALUES (?,?,?,?)",
            (clan, kind, now, payload),
        )


def save_roster(state, roster, now):
    clan = roster["id"]
    with state.db:
        snapshot(state, clan, "roster", roster, now)
        for member in roster["members"]:
            user = member["user"]
            if isinstance(user.get("name"), str) and user["name"]:
                state.db.execute(
                    "INSERT OR IGNORE INTO contribution_aliases VALUES (?,?,?)",
                    (clan, member["userId"], user["name"]),
                )
        health(state, clan, "roster", now)


def save_ledger(state, clan, events, now):
    if not isinstance(events, list):
        raise MonitorError("Contribution ledger schema changed.")
    rows = []
    for event in events:
        if not isinstance(event.get("id"), str) or not event["id"]:
            raise MonitorError("Contribution event identity missing.")
        rows.append((clan, event["id"], timestamp(event["createdAt"]), dumps(event)))
    previous = state.db.execute(
        "SELECT 1 FROM contribution_events WHERE clan=? LIMIT 1", (clan,)
    ).fetchone()
    overlap = any(
        state.db.execute(
            "SELECT 1 FROM contribution_events WHERE clan=? AND id=?", (clan, row[1])
        ).fetchone()
        for row in rows
    )
    # A disjoint window may have lost events. Do not invent continuity.
    gap = int(bool(previous and not overlap))
    with state.db:
        state.db.executemany(
            "INSERT OR IGNORE INTO contribution_events VALUES (?,?,?,?)", rows
        )
        health(state, clan, "ledger", now, gap=gap)


def save_siege(state, clan, data, now):
    if not isinstance(data.get("attackers"), list) or not data.get("region"):
        raise MonitorError("Contribution attackers schema changed.")
    people = data["attackers"]
    if (
        len({p.get("userId") for p in people}) != len(people)
        or data.get("attackerCount", len(people)) != len(people)
        or data.get("totalDamage", sum(int(p["damage"]) for p in people))
        != sum(int(p["damage"]) for p in people)
    ):
        raise MonitorError("Incomplete siege participants.")
    if not data.get("from"):
        if data["attackers"]:
            raise MonitorError("Contribution siege window missing.")
        return
    # API uses to=null while a siege is active.
    starts = timestamp(data["from"])
    ends = timestamp(data["to"]) if data.get("to") else None
    rows = []
    for user in data["attackers"]:
        if (user.get("clan") or {}).get("id") != clan:
            continue
        if not isinstance(user.get("userId"), str):
            raise MonitorError("Contribution attacker identity missing.")
        rows.append(
            (
                clan,
                data["region"],
                starts,
                ends,
                user["userId"],
                user.get("name") or user["userId"],
                int(user["damage"]),
                int(user["hits"]),
                now,
            )
        )
    with state.db:
        snapshot(state, clan, "siege:" + data["region"], data, now)
        state.db.executemany(
            """INSERT INTO contribution_sieges VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(clan,region,starts,user_id) DO UPDATE SET
            ends=COALESCE(excluded.ends,ends),name=excluded.name,
            damage=MAX(damage,excluded.damage),hits=MAX(hits,excluded.hits),
            observed=excluded.observed""",
            rows,
        )


def reconcile_stats_win(state, clan, region, data, history, now):
    """Reconcile the statistics projection only, after save_siege validates the report.
    An interim peak can exceed the official damage. Keep the source snapshots.
    """
    if data.get("region") != region or not data.get("to") or not data.get("from"):
        return
    end, start = timestamp(data["to"]), timestamp(data["from"])
    if now < end or not start < end:
        return
    winner = next(
        (
            x
            for x in history
            if x["clanId"] == clan and abs(timestamp(x["wonAt"]) - end) < 1
        ),
        None,
    )
    if not winner:
        return
    players = {
        p["userId"]: (int(p["damage"]), int(p["hits"]))
        for p in data["attackers"]
        if (p.get("clan") or {}).get("id") == clan
    }
    if not players or sum(d for d, _ in players.values()) != int(winner["damage"]):
        return
    current = {
        uid: (d, h)
        for uid, d, h in state.db.execute(
            "SELECT user_id,damage,hits FROM contribution_sieges "
            "WHERE clan=? AND region=? AND starts=? AND ends=?",
            (clan, region, start, end),
        )
    }
    if current.keys() != players.keys() or current == players:
        return
    state.db.executemany(
        "UPDATE contribution_sieges SET damage=?,hits=? "
        "WHERE clan=? AND region=? AND starts=? AND ends=? AND user_id=?",
        [(d, h, clan, region, start, end, uid) for uid, (d, h) in players.items()],
    )


def check_siege_history(state, clan, region, history, since):
    """A missed winning siege must not silently disappear from the denominator."""
    if not isinstance(history, list):
        raise MonitorError("Invalid siege history.")
    for item in history:
        if item["clanId"] != clan or timestamp(item["wonAt"]) < since:
            continue
        end = timestamp(item["wonAt"])
        rows = state.db.execute(
            "SELECT damage,observed FROM contribution_sieges "
            "WHERE clan=? AND region=? AND ABS(ends-?)<1",
            (clan, region, end),
        ).fetchall()
        if (
            not rows
            or sum(r[0] for r in rows) != int(item["damage"])
            or any(r[1] < end for r in rows)
        ):
            raise MonitorError(
                "Missing final participants: " + region + " " + item["wonAt"]
            )


async def get(game, endpoint):
    try:
        headers = {
            "Telegram-Data": load_auth(),
            "Telegram-Bot": "GAME",
            "Accept": "application/json",
        }
        response = await game.http.get(GAME_API + endpoint, headers=headers)
        data = response.json()
        if response.status_code != 200 or data.get("ok") is not True:
            raise MonitorError("Contribution API unavailable.")
        return data["result"]
    except (httpx.HTTPError, ValueError, KeyError, AttributeError):
        raise MonitorError("Contribution API unavailable.") from None


async def collect(state, game, cfg, *, roster=None):
    schema(state)
    if roster is None:
        roster = await get(game, "/clan")
    roster_names(roster, cfg)  # Reject a different clan before storing anything.
    clan, now = roster["id"], time.time()
    save_roster(state, roster, now)
    state.set("contribution_clan", clan)
    for source, endpoint in [("ledger", "/clan/ledger"), ("mission", "/clan/mission")]:
        try:
            result = await get(game, endpoint)
            if source == "ledger":
                save_ledger(state, clan, result, time.time())
            else:
                if not isinstance(result, dict) or "mission" not in result:
                    raise MonitorError("Contribution mission schema changed.")
                # Countdown changes do not warrant a full snapshot every minute.
                result = json.loads(dumps(result))
                if isinstance(result.get("mission"), dict):
                    result["mission"].pop("leftTime", None)
                with state.db:
                    snapshot(state, clan, "mission", result, time.time())
                    health(state, clan, source, time.time())
        except Exception:
            with state.db:
                health(state, clan, source, time.time(), "Источник временно недоступен")


async def collect_sieges(state, game, cfg):
    clan = cfg["own_clan_id"]
    now = time.time()
    try:
        lands = await get(game, "/lands")
        failed = False
        issues = []
        for land in lands["lands"]:
            try:
                data = await get(
                    game, "/land/" + quote(land["region"], safe="") + "/attackers"
                )
                save_siege(state, clan, data, time.time())
                history = await get(
                    game, "/land/" + quote(land["region"], safe="") + "/history"
                )
                with state.db:
                    snapshot(
                        state,
                        clan,
                        "siege_history:" + land["region"],
                        history,
                        time.time(),
                    )
                    reconcile_stats_win(
                        state, clan, land["region"], data, history, time.time()
                    )
                since = state.get("history_start", now)
                check_siege_history(state, clan, land["region"], history, since)
            except Exception as exc:
                failed = True
                issues.append({"region": land["region"], "error": type(exc).__name__})
        state.set("contribution_recovery_issues", issues)
        with state.db:
            health(
                state,
                clan,
                "sieges",
                time.time(),
                "Не все осады обновлены" if failed else None,
            )
    except Exception:
        with state.db:
            health(state, clan, "sieges", time.time(), "Источник временно недоступен")


def report(state, days=7, *, now=None, data_only=False, timeline=None):
    schema(state)
    now = time.time() if now is None else now
    clan = state.get("contribution_clan")
    if not clan:
        if data_only:
            return None
        return [
            "Статистика ещё не собрана. Повторите /clanstats через несколько минут."
        ]
    since = now - days * 86400 if days else 0
    rows = {}

    def add(row, at, key, value):
        row[key] += value
        if timeline is not None:
            if days:
                step = 3600 if days == 1 else 86400
                bucket = int(at // step) * step
            else:
                bucket = int(
                    datetime.fromtimestamp(at, timezone.utc)
                    .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
                    .timestamp()
                )
            point = timeline.setdefault(bucket, {})
            point[key] = point.get(key, 0) + value

    def person(uid, name=None):
        if uid not in rows:
            rows[uid] = dict(
                name=name or uid,
                coins=0,
                missions=0,
                mission_coins=0,
                items=0,
                xp=0,
                internal_xp=0,
                hunt=0,
                damage=0,
                hits=0,
                sieges=0,
            )
        return rows[uid]

    latest = state.db.execute(
        """SELECT payload FROM contribution_snapshots
        WHERE clan=? AND kind='roster' ORDER BY at DESC LIMIT 1""",
        (clan,),
    ).fetchone()
    if latest:
        for member in json.loads(latest[0])["members"]:
            person(member["userId"], member["user"]["name"])
    aliases = defaultdict(set)
    for uid, name in state.db.execute(
        "SELECT user_id,name FROM contribution_aliases WHERE clan=?", (clan,)
    ):
        if isinstance(name, str) and name:
            aliases[name.casefold()].add(uid)
    unresolved = 0
    for at, payload in state.db.execute(
        "SELECT at,payload FROM contribution_events WHERE clan=? AND at>=? AND at<=? ORDER BY at",
        (clan, since, now),
    ):
        event = json.loads(payload)
        kind, info = event.get("type", ""), event.get("info") or {}
        if kind not in (
            "contribution",
            "mission-contribution",
            "distribute",
            "xp:hunt-received",
            "xp:hunt-spent",
            "xp:level-up",
        ):
            continue
        if kind == "distribute":
            uid = info.get("userId")
        else:
            matches = aliases.get(str(event.get("actorName") or "").casefold(), set())
            uid = next(iter(matches)) if len(matches) == 1 else None
        if not uid:
            unresolved += 1
            continue
        row = person(uid, event.get("actorName") if kind != "distribute" else None)
        amount = event.get("amount", 0)
        if kind == "contribution" and event.get("currency") == "coins":
            add(row, at, "coins", amount)
        elif kind == "mission-contribution":
            add(row, at, "missions", info.get("points", 0))
            add(row, at, "mission_coins", info.get("coins", 0))
            add(
                row,
                at,
                "items",
                sum(item.get("amount", 0) for item in info.get("items", [])),
            )
        elif kind == "distribute" and event.get("currency") == "hunt":
            add(row, at, "hunt", abs(amount))
        elif kind.startswith("xp:") and event.get("currency") == "xp":
            add(
                row,
                at,
                "internal_xp" if info.get("type") == "clan:distribute:hunt" else "xp",
                amount,
            )
    # Whole siege is assigned to its end date; never sum cumulative polling samples.
    for uid, name, damage, hits, at in state.db.execute(
        """SELECT user_id,name,damage,hits,ends
        FROM contribution_sieges WHERE clan=? AND ends>=? AND ends<=?""",
        (clan, since, now),
    ):
        row = person(uid, name)
        add(row, at, "damage", damage)
        add(row, at, "hits", hits)
        add(row, at, "sieges", 1)
    dates = lambda at: datetime.fromtimestamp(at, timezone.utc).strftime("%d.%m %H:%M")
    statuses = state.db.execute(
        "SELECT source,first,last,error,gaps FROM contribution_health WHERE clan=?",
        (clan,),
    ).fetchall()
    if data_only:
        return {
            "rows": list(rows.values()),
            "statuses": statuses,
            "days": days,
            "now": now,
            "unresolved": unresolved,
            "error": state.get("contribution_worker_error"),
            "clan": json.loads(latest[0]).get("name", "Клан") if latest else "Клан",
        }
    title = f"Вклад участников · {'за ' + str(days) + ' дн.' if days else 'вся собранная история'}"
    header = [
        title,
        "Время UTC. Нули означают отсутствие сохранённых событий, а не доказанное бездействие.",
    ]
    labels = {
        "roster": "Состав",
        "ledger": "Журнал",
        "mission": "Миссии",
        "sieges": "Осады",
    }
    for source, first, last, error, gaps in statuses:
        header.append(
            f"{labels.get(source, source)}: обновлено {dates(last) if last else 'никогда'}"
            + (f"; сбор с {dates(first)}" if first else "")
            + (f"; {error}" if error else "")
            + (f"; возможных пропусков: {gaps}" if gaps else "")
        )
    if state.get("contribution_worker_error"):
        header.append(state.get("contribution_worker_error"))
    header += [
        "До начала сбора доступен лишь хвост журнала. История может быть неполной.",
        "Осады — завершённые, по дате окончания; урон — последний наблюдавшийся итог.",
        "Имена в журнале сопоставлены с составом; переименования могут влиять на точность.",
        f"Событий без однозначного участника: {unresolved}.",
    ]
    pages = ["\n".join(header)]
    blocks = []
    for row in sorted(rows.values(), key=lambda r: r["name"].casefold()):
        num = lambda value: (
            f"{value:,}" if isinstance(value, int) else f"{value:,.10g}"
        ).replace(",", " ")
        blocks.append(
            f"{row['name']}\n"
            f"Казна: {num(row['coins'])} монет\n"
            f"Миссии: {num(row['missions'])} очк. · {num(row['mission_coins'])} монет · {num(row['items'])} предм.\n"
            f"XP клана: {num(row['xp'])} (от выплат отдельно: {num(row['internal_xp'])})\n"
            f"Осады: {row['sieges']} · ударов {row['hits']} · урон {num(row['damage'])}\n"
            f"Получено: {num(row['hunt'])} HUNT"
        )
    page = ""
    for block in blocks:
        if len(page) + len(block) > 3000:
            pages.append(page)
            page = ""
        page += ("\n\n" if page else "") + block
    if page:
        pages.append(page)
    pages.append(
        "Период: /clanstats 1 · /clanstats 7 · /clanstats 30 · /clanstats all\n"
        "Без аргумента — 7 дней. Общий балл не рассчитывается."
    )
    return pages
