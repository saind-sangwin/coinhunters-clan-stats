"""Read-only clan shelter inventory; unknown/stale data is never a known empty list."""

import asyncio
import time
from urllib.parse import quote

import httpx

from .common import GAME_API, MonitorError, load_auth

SCHEMA_VERSION = 2
RETRY_SECONDS = 300
BATCH_TIMEOUT = 20
CONCURRENCY = 3


def member_records(roster):
    records, seen = [], set()
    for member in roster["members"]:
        user = member["user"]
        uid = member.get("userId", user.get("id"))
        if (
            not isinstance(uid, str)
            or not uid
            or len(uid) > 128
            or uid in seen
            or user.get("id", uid) != uid
        ):
            raise MonitorError(
                "Clan member identity is missing, duplicated or inconsistent."
            )
        seen.add(uid)
        records.append(
            {
                "user_id": uid,
                "member_id": member.get("id"),
                "name": user.get("name"),
                "rank": member.get("rank"),
                "joined_at": member.get("joinedAt"),
                "is_recruit": member.get("isRecruit"),
                "recruit_until": member.get("recruitUntil"),
            }
        )
    return records


def normalize_shelters(payload):
    if not isinstance(payload, list):
        raise MonitorError("Member shelters schema changed.")
    result, seen = [], set()
    for item in payload:
        if (
            not isinstance(item, dict)
            or any(
                not isinstance(item.get(k), str) or not item[k]
                for k in ("id", "region", "type")
            )
            or type(item.get("level")) is not int
            or item["level"] < 0
            or type(item.get("isOnMarket")) is not bool
            or item["id"] in seen
        ):
            raise MonitorError("Member shelter fields are invalid or duplicated.")
        seen.add(item["id"])
        result.append(
            {k: item[k] for k in ("id", "region", "type", "level", "isOnMarket")}
        )
    return sorted(result, key=lambda item: (item["region"], item["id"]))


async def collect_shelters(
    game,
    roster,
    previous=None,
    *,
    retry_failed=False,
    selected=None,
    sequential=False,
    progress=None,
):
    now = time.time()
    previous = previous or {}
    if (
        previous.get("clan_id") != roster["id"]
        or previous.get("schema_version") != SCHEMA_VERSION
    ):
        previous = {}
    old = previous.get("members", {})
    targets = [
        m["user_id"]
        for m in roster["members"]
        if not retry_failed or old.get(m["user_id"], {}).get("status") != "ok"
    ]
    if selected:
        targets = [uid for uid in targets if uid == selected]
    semaphore, halted = (
        asyncio.Semaphore(1 if sequential else CONCURRENCY),
        asyncio.Event(),
    )
    blocked_until = previous.get("blocked_until", 0)
    results = {}

    async def fetch(uid):
        nonlocal blocked_until
        async with semaphore:
            if sequential and not halted.is_set():
                await asyncio.sleep(0.35)
                if progress is not None:
                    progress["done"] += 1
            if halted.is_set() or time.time() < blocked_until:
                return {"error": "retry_deferred"}
            try:
                response = await game.http.get(
                    GAME_API + "/clan/members/" + quote(uid, safe="") + "/condos",
                    headers=headers,
                    timeout=httpx.Timeout(8, connect=5),
                )
                code = response.status_code
                if code != 200:
                    if code in (401, 403, 429):
                        retry = response.headers.get("Retry-After", "")
                        delay = max(RETRY_SECONDS, int(retry) if retry.isdigit() else 0)
                        blocked_until = max(blocked_until, time.time() + delay)
                        halted.set()
                    return {"error": f"http_{code}"}
                data = response.json()
                if not isinstance(data, dict) or data.get("ok") is not True:
                    return {"error": "rejected"}
                return {
                    "shelters": normalize_shelters(data.get("result")),
                    "observed_at": time.time(),
                }
            except httpx.HTTPError:
                return {"error": "network_failure"}
            except (ValueError, MonitorError):
                return {"error": "invalid_schema"}

    if targets and now >= blocked_until:
        headers = {
            "Telegram-Data": load_auth(),
            "Telegram-Bot": "GAME",
            "Accept": "application/json",
        }
        tasks = {asyncio.create_task(fetch(uid)): uid for uid in targets}
        try:
            done, pending = await asyncio.wait(
                tasks,
                timeout=BATCH_TIMEOUT if not sequential else max(30, len(targets) * 3),
            )
            results = {tasks[task]: task.result() for task in done}
            results.update(
                {tasks[task]: {"error": "batch_timeout"} for task in pending}
            )
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    else:
        results = {uid: {"error": "retry_deferred"} for uid in targets}

    members = {}
    for member in roster["members"]:
        uid = member["user_id"]
        last = old.get(uid, {})
        result = results.get(uid)
        if (
            result is None
        ):  # A successful member is not fetched again during a partial retry.
            members[uid] = {**last, **member}
        elif "shelters" in result:
            members[uid] = {
                **member,
                **result,
                "attempted_at": now,
                "status": "ok",
                "error": None,
            }
        else:
            known = last.get("observed_at") is not None and isinstance(
                last.get("shelters"), list
            )
            members[uid] = {
                **member,
                "shelters": last["shelters"] if known else None,
                "observed_at": last.get("observed_at") if known else None,
                "attempted_at": now,
                "status": "stale" if known else "unknown",
                "error": result["error"],
            }
    complete = all(
        member.get("status") == "ok"
        and (not selected or now - member.get("observed_at", 0) < 600)
        for member in members.values()
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "clan_id": roster["id"],
        "clan_tag": roster["tag"],
        "roster_at": roster["at"],
        "attempted_at": now,
        "complete": complete,
        "members": members,
        "retry_at": None
        if complete
        else max(time.time() + RETRY_SECONDS, blocked_until),
        "blocked_until": blocked_until,
    }


def shelter_summary(snapshot):
    """Safe status metadata; no player names, IDs, or credentials in the log."""
    if not snapshot:
        return None
    members = list(snapshot["members"].values())
    return {
        "roster_at": snapshot["roster_at"],
        "attempted_at": snapshot["attempted_at"],
        "complete": snapshot["complete"],
        "members": len(members),
        "fresh_members": sum(m["status"] == "ok" for m in members),
        "stale_members": sum(m["status"] == "stale" for m in members),
        "unknown_members": sum(m["status"] == "unknown" for m in members),
        "known_shelters": sum(len(m["shelters"] or []) for m in members),
        "retry_at": snapshot["retry_at"],
    }


def condo_level(item):
    """Client defaults absent/null levels to L1; reject unknown paid-asset formats."""
    level = item.get("level")
    if level is None:
        return 1
    if type(level) is not int or level not in (1, 2):
        raise MonitorError("Unsupported condo level.")
    return level


def condo_shares(items):
    return sum({s["id"]: condo_level(s) for s in items}.values())
