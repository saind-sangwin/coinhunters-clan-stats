import json
import re
from html import escape

from .common import CATALOG, MonitorError

SHAPES = {
    "wolf": "Волк",
    "dragon": "Дракон",
    "ak47": "Автомат",
    "skull": "Череп",
    "biohazard": "Биологическая опасность",
    "gas-mask": "Противогаз",
    "crown": "Корона",
    "crossed-swords": "Скрещённые мечи",
    "radiation": "Радиация",
    "claw-paw": "Лапа с когтями",
    "undead-skull": "Череп нежити",
    "shark": "Акула",
    "cherry-blossom": "Сакура",
    "gas-mask-skull": "Череп в противогазе",
    "skull-coins": "Череп с монетами",
    "grim-reaper": "Жнец",
    "bear": "Медведь",
    "compass": "Компас",
    "blue-flame-skull": "Череп в синем пламени",
    "crossed-bullets": "Скрещённые патроны",
}


def emblem_meta(clan):
    value = clan.get("emblem")
    return (
        {key: item for key, item in value.items() if isinstance(item, str)}
        if isinstance(value, dict)
        else {}
    )


EMOJI_FILE = CATALOG / "telegram-emojis.json"
# Distinct fallback emoji also let us verify the returned shape/emoji mapping,
# without relying on the position of an item in the remote sticker set.
FALLBACKS = dict(
    zip(
        SHAPES,
        (
            "🐺",
            "🐉",
            "🔫",
            "💀",
            "☣️",
            "😷",
            "👑",
            "⚔️",
            "☢️",
            "🐾",
            "🧟",
            "🦈",
            "🌸",
            "👹",
            "🪙",
            "☠️",
            "🐻",
            "🧭",
            "🔥",
            "💥",
        ),
    )
)


def read_emojis(path=None):
    path = path or EMOJI_FILE
    if not path.exists():
        return {}
    try:
        items = json.loads(path.read_text("utf-8"))["emojis"]
        if not isinstance(items, dict):
            raise ValueError()
        for shape, item in items.items():
            if (
                shape not in SHAPES
                or not isinstance(item, dict)
                or not re.fullmatch(
                    r"[0-9]{1,30}", str(item.get("custom_emoji_id", ""))
                )
                or item.get("fallback") != FALLBACKS[shape]
            ):
                raise ValueError()
        return items
    except (OSError, ValueError, KeyError, TypeError):
        raise MonitorError(
            "Invalid clan emoji mapping in catalog/telegram-emojis.json."
        ) from None


def clan_emoji(clan, mapping):
    return mapping.get(emblem_meta(clan).get("shape", ""))


def emoji_html(clan, mapping):
    item = clan_emoji(clan, mapping)
    if not item:
        return ""
    return f'<tg-emoji emoji-id="{item["custom_emoji_id"]}">{escape(item["fallback"])}</tg-emoji> '


def rich_emoji_ids(value):
    if isinstance(value, dict):
        if value.get("type") == "custom_emoji":
            yield str(value["custom_emoji_id"])
        else:
            for child in value.values():
                yield from rich_emoji_ids(child)
    elif isinstance(value, list):
        for child in value:
            yield from rich_emoji_ids(child)


def rich_emoji_text(value):
    """Flatten rich text for auditing exact emoji-to-tag adjacency."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(rich_emoji_text(child) for child in value)
    if isinstance(value, dict):
        if value.get("type") == "custom_emoji":
            return f"⟦emoji:{value['custom_emoji_id']}⟧"
        if "text" in value:
            return rich_emoji_text(value["text"])
        return "".join(
            rich_emoji_text(child) for key, child in value.items() if key != "type"
        )
    return ""
