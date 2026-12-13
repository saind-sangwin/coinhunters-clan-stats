import json
import re
from html import escape

from .common import CATALOG, MonitorError

EMOJI_FILE = CATALOG / "location-emojis.json"
FALLBACKS = {
    "survivor-camp": "🏕️",
    "supply-barn": "🐄",
    "haystack-field": "🌾",
    "fuel-depot": "🛢️",
    "bulldozer-yard": "🚜",
    "checkpoint-charlie": "🚧",
    "muddy-patch": "🟫",
    "swampy-ground": "🐊",
    "ruined-house": "🏚️",
    "sos-shelter": "🆘",
    "wrecked-house": "🛒",
    "water-plant": "💧",
    "abandoned-checkpoint": "🛂",
    "helipad": "🚁",
    "robbed-truck": "🚚",
    "west-lighthouse": "🗼",
    "soon-airdrop": "🌱",
    "bay": "⚓",
    "pirates": "🏴‍☠️",
    "cemetery": "🪦",
    "mines": "⛏️",
    "radiostation": "📡",
    "metro-1": "🚇",
    "containers": "📦",
    "las-vegas": "🎰",
    "volcano": "⚗️",
    "titanium-plant": "🏭",
    "nuclear-power-plant": "☢️",
    "military-plant": "🪖",
    "circus": "🎪",
    "fuel": "⛽",
    "ufo": "🛸",
    "stadion": "🏟️",
    "highway": "🛣️",
    "bridge": "🌉",
}


def read_location_emojis(path=None):
    path = path or EMOJI_FILE
    if not path.exists():
        return {}
    try:
        items = json.loads(path.read_text("utf-8"))["emojis"]
        if not isinstance(items, dict):
            raise ValueError()
        for region, item in items.items():
            if (
                region not in FALLBACKS
                or not isinstance(item, dict)
                or not re.fullmatch(
                    r"[0-9]{1,30}", str(item.get("custom_emoji_id", ""))
                )
                or item.get("fallback") != FALLBACKS[region]
            ):
                raise ValueError()
        return items
    except (OSError, ValueError, KeyError, TypeError):
        raise MonitorError("Invalid location custom emoji mapping.") from None


def location_html(region, mapping):
    icon = mapping.get(region)
    if not icon:
        return ""
    return f'<tg-emoji emoji-id="{icon["custom_emoji_id"]}">{escape(icon["fallback"])}</tg-emoji>'
