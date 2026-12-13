import json
import re
from html import escape

from .common import CATALOG, MonitorError


def read_mosaics(path=None):
    path = path or CATALOG / "mosaics.json"
    if not path.exists():
        return {}
    try:
        result = json.loads(path.read_text())["locations"]
        for tiles in result.values():
            if len(tiles) != 4 or not all(
                re.fullmatch("[0-9]{1,30}", t["custom_emoji_id"])
                and isinstance(t["fallback"], str)
                for t in tiles
            ):
                raise ValueError
        return result
    except (ValueError, KeyError, TypeError, AttributeError):
        raise MonitorError("Invalid mosaic catalog.") from None


def mosaic_html(region, mapping):
    tiles = mapping.get(region)
    if not tiles:
        return ""
    tags = [
        f'<tg-emoji emoji-id="{tile["custom_emoji_id"]}">{escape(tile["fallback"])}</tg-emoji>'
        for tile in tiles
    ]
    return "".join(tags[:2]) + "<br>" + "".join(tags[2:])
