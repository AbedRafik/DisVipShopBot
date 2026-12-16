"""Environment-based bootstrap configuration for DisVipShopBot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

from dotenv import load_dotenv


def _required_text(name: str, environ: Mapping[str, str]) -> str:
    value = environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _snowflake(name: str, environ: Mapping[str, str]) -> int:
    raw_value = _required_text(name, environ)
    if not raw_value.isascii() or not raw_value.isdigit():
        raise RuntimeError(f"{name} must be a positive Discord ID containing digits only")
    value = int(raw_value)
    if value <= 0:
        raise RuntimeError(f"{name} must be a positive Discord ID")
    return value


def _optional_snowflake(name: str, environ: Mapping[str, str]) -> int | None:
    raw_value = environ.get(name, "").strip()
    if not raw_value:
        return None
    if not raw_value.isascii() or not raw_value.isdigit() or int(raw_value) <= 0:
        raise RuntimeError(f"{name} must be a positive Discord ID containing digits only")
    return int(raw_value)


@dataclass(frozen=True, slots=True)
class Settings:
    discord_token: str
    guild_id: int
    paid_category_id: int | None
    seller_role_id: int | None
    log_channel_id: int | None
    port: int
    data_dir: str


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Load and validate bootstrap settings; IDs may be configured later in Discord."""
    if environ is None:
        load_dotenv()
        source: Mapping[str, str] = os.environ
    else:
        source = environ

    token = _required_text("DISCORD_TOKEN", source)
    port_raw = source.get("PORT", "8080").strip()
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise RuntimeError("PORT must be an integer between 1 and 65535") from exc
    if not 1 <= port <= 65535:
        raise RuntimeError("PORT must be an integer between 1 and 65535")

    return Settings(
        discord_token=token,
        guild_id=_snowflake("GUILD_ID", source),
        paid_category_id=_optional_snowflake("PAID_VIP_CATEGORY_ID", source),
        seller_role_id=_optional_snowflake("SELLER_ROLE_ID", source),
        log_channel_id=_optional_snowflake("LOG_CHANNEL_ID", source),
        port=port,
        data_dir=source.get("DATA_DIR", "data").strip() or "data",
    )
