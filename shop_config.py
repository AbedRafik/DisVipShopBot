"""Persistent, validated shop configuration managed through Discord."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from config import Settings

logger = logging.getLogger(__name__)


def _valid_id(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    return None


@dataclass(slots=True)
class ShopConfig:
    paid_category_id: int | None
    seller_role_id: int | None
    log_channel_id: int | None
    vip_roles: dict[str, tuple[float, int]]


class ShopConfigStore:
    """Store shop settings atomically so administrator changes survive restarts."""

    def __init__(self, data_dir: str | Path = "data") -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "shop_config.json"

    def load(
        self, settings: Settings, default_vip_roles: Mapping[str, tuple[float, int]]
    ) -> ShopConfig:
        config = ShopConfig(
            paid_category_id=settings.paid_category_id,
            seller_role_id=settings.seller_role_id,
            log_channel_id=settings.log_channel_id,
            vip_roles=dict(default_vip_roles),
        )
        if not self.path.exists():
            return config

        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("The settings file must contain a JSON object")
        except json.JSONDecodeError as exc:
            logger.warning(
                "Shop settings file %s is invalid (%s); environment defaults will be used",
                self.path,
                exc,
            )
            return config
        except OSError:
            logger.exception("Could not read shop settings; environment defaults will be used")
            return config
        except ValueError as exc:
            logger.warning(
                "Shop settings file %s has invalid data (%s); environment defaults will be used",
                self.path,
                exc,
            )
            return config

        for key in ("paid_category_id", "seller_role_id", "log_channel_id"):
            if key in payload:
                value = payload[key]
                setattr(config, key, _valid_id(value) if value is not None else None)

        saved_products = payload.get("vip_roles")
        if isinstance(saved_products, dict):
            used_role_ids: set[int] = set()
            for name, current in config.vip_roles.items():
                record = saved_products.get(name)
                if not isinstance(record, dict):
                    used_role_ids.add(current[1])
                    continue
                try:
                    price = float(record.get("price", current[0]))
                except (TypeError, ValueError):
                    price = current[0]
                role_id = _valid_id(record.get("role_id", current[1]))
                if not math.isfinite(price) or not 0 < price <= 1_000_000:
                    price = current[0]
                if role_id is None or role_id in used_role_ids:
                    role_id = current[1]
                used_role_ids.add(role_id)
                config.vip_roles[name] = (price, role_id)
        return config

    def save(self, config: ShopConfig) -> None:
        payload = {
            "paid_category_id": config.paid_category_id,
            "seller_role_id": config.seller_role_id,
            "log_channel_id": config.log_channel_id,
            "vip_roles": {
                name: {"price": price, "role_id": role_id}
                for name, (price, role_id) in config.vip_roles.items()
            },
        }
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.data_dir,
                prefix=".shop_config.",
                suffix=".tmp",
                delete=False,
            ) as file:
                temporary_path = file.name
                json.dump(payload, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary_path, self.path)
            temporary_path = None
            try:
                self.path.chmod(0o600)
            except OSError:
                logger.debug("Could not restrict permissions on %s", self.path)
        finally:
            if temporary_path is not None:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    logger.warning("Could not remove temporary configuration file")
