"""Persistent, validated shop configuration managed through Discord."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass, field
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
    role_durations_days: dict[str, int | None] = field(default_factory=dict)


class ShopConfigStore:
    """Store shop settings atomically so administrator changes survive restarts."""

    def __init__(self, data_dir: str | Path = "data") -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "shop_config.json"

    def load(
        self,
        settings: Settings,
        default_vip_roles: Mapping[str, tuple[float, int]],
        default_role_durations_days: Mapping[str, int | None] | None = None,
    ) -> ShopConfig:
        default_durations = dict(default_role_durations_days or {})
        config = ShopConfig(
            paid_category_id=settings.paid_category_id,
            seller_role_id=settings.seller_role_id,
            log_channel_id=settings.log_channel_id,
            vip_roles=dict(default_vip_roles),
            role_durations_days={
                name: default_durations.get(name) for name in default_vip_roles
            },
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
            # A saved catalogue is authoritative: deleted products must stay deleted,
            # and products added through Discord must survive a restart.
            defaults = dict(default_vip_roles)
            catalogue: dict[str, tuple[float, int]] = {}
            role_durations: dict[str, int | None] = {}
            used_role_ids: set[int] = set()

            for name, record in saved_products.items():
                if not isinstance(name, str) or not name.strip() or len(name) > 100:
                    logger.warning("Skipping a shop product with an invalid name")
                    continue
                if not isinstance(record, dict):
                    logger.warning("Skipping shop product %r with invalid data", name)
                    continue

                fallback = defaults.get(name)
                default_price = fallback[0] if fallback else 0.0
                default_role_id = fallback[1] if fallback else None

                try:
                    price = float(record.get("price", default_price))
                except (TypeError, ValueError):
                    price = default_price
                if not math.isfinite(price) or not 0 < price <= 1_000_000:
                    price = default_price
                if price <= 0:
                    logger.warning("Skipping shop product %r with an invalid price", name)
                    continue

                role_id = _valid_id(record.get("role_id", default_role_id))
                if role_id is None or role_id in used_role_ids:
                    role_id = default_role_id
                if role_id is None or role_id in used_role_ids:
                    logger.warning("Skipping shop product %r with an invalid or duplicate role", name)
                    continue

                duration = record.get("duration_days", default_durations.get(name))
                if duration is not None and (
                    isinstance(duration, bool)
                    or not isinstance(duration, int)
                    or not 1 <= duration <= 36500
                ):
                    logger.warning(
                        "Invalid duration for shop product %r; using permanent access", name
                    )
                    duration = None

                catalogue[name] = (price, role_id)
                role_durations[name] = duration
                used_role_ids.add(role_id)

            if len(catalogue) > 25:
                logger.warning("Shop catalogue exceeds Discord's 25-option limit; extra products were skipped")
                catalogue = dict(list(catalogue.items())[:25])
            config.vip_roles = catalogue
            config.role_durations_days = role_durations
        return config

    def save(self, config: ShopConfig) -> None:
        payload = {
            "paid_category_id": config.paid_category_id,
            "seller_role_id": config.seller_role_id,
            "log_channel_id": config.log_channel_id,
            "vip_roles": {
                name: {
                    "price": price,
                    "role_id": role_id,
                    "duration_days": config.role_durations_days.get(name),
                }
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
