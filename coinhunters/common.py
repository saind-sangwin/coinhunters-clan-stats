"""Server configuration and game API endpoint."""

import os
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

GAME_API = "https://europe-central2-coinhuntersprod.cloudfunctions.net/api"
CONFIG = Path(os.getenv("COINHUNTERS_CONFIG", "config.toml")).resolve()
CATALOG = CONFIG.parent / "catalog"


class MonitorError(Exception):
    pass


def load_auth():
    try:
        with CONFIG.open("rb") as f:
            value = tomllib.load(f)["game_init_data"]
        if isinstance(value, str) and value.strip():
            return value.strip()
    except (OSError, ValueError, KeyError):
        pass
    raise MonitorError("Проверьте game_init_data в конфигурации сервера.")


def settings():
    try:
        with CONFIG.open("rb") as f:
            raw = tomllib.load(f)
    except (OSError, ValueError):
        raise MonitorError("Не удалось прочитать конфигурацию сервера.") from None
    with Path(__file__).parent.parent.joinpath("config.example.toml").open("rb") as f:
        cfg = tomllib.load(f)
    cfg.update({k: raw[k] for k in cfg if k in raw})
    cfg.pop("game_init_data")
    load_auth()
    if not cfg["bot_token"] or type(cfg["chat_id"]) is not int or cfg["chat_id"] >= 0:
        raise MonitorError("Укажите bot_token и числовой chat_id группы.")
    if cfg["miniapp_url"] and not cfg["miniapp_url"].startswith("https://"):
        raise MonitorError("Для Mini App требуется HTTPS.")
    for key in ("board_interval", "stats_interval", "siege_interval", "miniapp_port"):
        if type(cfg[key]) is not int or cfg[key] < 1:
            raise MonitorError(f"Проверьте параметр {key}.")
    ZoneInfo(cfg["timezone"])
    return cfg
