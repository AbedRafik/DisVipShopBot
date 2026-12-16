"""Durable scheduling for temporary VIP role assignments."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _positive_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


@dataclass(frozen=True, slots=True)
class RoleExpiration:
    guild_id: int
    member_id: int
    role_id: int
    expires_at: datetime

    @property
    def key(self) -> str:
        return f"{self.guild_id}:{self.member_id}:{self.role_id}"


class RoleExpirationStore:
    """Persist role expirations so restarts and host redeployments do not reset them."""

    def __init__(self, data_dir: str | Path = "data") -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "role_expirations.json"
        self._records = self._load()

    def _load(self) -> dict[str, RoleExpiration]:
        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                "Role expiration data could not be read. Refusing to start so temporary "
                "VIP roles are not silently made permanent. Restore or repair role_expirations.json."
            ) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("version") != 1
            or not isinstance(payload.get("expirations"), list)
        ):
            raise RuntimeError(
                "Role expiration data has an unsupported or invalid structure. "
                "Restore or repair role_expirations.json before restarting the bot."
            )

        records: dict[str, RoleExpiration] = {}
        for item in payload["expirations"]:
            if not isinstance(item, dict):
                raise RuntimeError("Role expiration data contains a malformed record")
            guild_id = _positive_id(item.get("guild_id"))
            member_id = _positive_id(item.get("member_id"))
            role_id = _positive_id(item.get("role_id"))
            raw_expiry = item.get("expires_at")
            if not all((guild_id, member_id, role_id)) or not isinstance(raw_expiry, str):
                raise RuntimeError("Role expiration data contains invalid IDs or expiry values")
            try:
                expiry = datetime.fromisoformat(raw_expiry)
            except ValueError as exc:
                raise RuntimeError("Role expiration data contains an invalid timestamp") from exc
            if expiry.tzinfo is None or expiry.utcoffset() is None:
                raise RuntimeError("Role expiration data contains a timestamp without a timezone")
            expiry = expiry.astimezone(timezone.utc)
            record = RoleExpiration(guild_id, member_id, role_id, expiry)
            if record.key in records:
                raise RuntimeError("Role expiration data contains a duplicate member/role record")
            records[record.key] = record
        return records

    def _write(self, records: dict[str, RoleExpiration]) -> None:
        payload = {
            "version": 1,
            "expirations": [
                {
                    "guild_id": record.guild_id,
                    "member_id": record.member_id,
                    "role_id": record.role_id,
                    "expires_at": record.expires_at.astimezone(timezone.utc).isoformat(),
                }
                for record in sorted(records.values(), key=lambda item: item.expires_at)
            ],
        }
        self.data_dir.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.data_dir,
                prefix=".role_expirations.",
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
                    logger.warning("Could not remove temporary role expiration file")

    def set_expiration(
        self,
        guild_id: int,
        member_id: int,
        role_id: int,
        expires_at: datetime,
    ) -> RoleExpiration:
        ids = (_positive_id(guild_id), _positive_id(member_id), _positive_id(role_id))
        if not all(ids):
            raise ValueError("Guild, member, and role IDs must be positive integers")
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            raise ValueError("expires_at must be timezone-aware")
        record = RoleExpiration(*ids, expires_at.astimezone(timezone.utc))
        updated = dict(self._records)
        updated[record.key] = record
        self._write(updated)
        self._records = updated
        return record

    def clear_expiration(self, guild_id: int, member_id: int, role_id: int) -> bool:
        key = f"{guild_id}:{member_id}:{role_id}"
        if key not in self._records:
            return False
        updated = dict(self._records)
        updated.pop(key, None)
        self._write(updated)
        self._records = updated
        return True

    def due(self, now: datetime | None = None) -> tuple[RoleExpiration, ...]:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        current = current.astimezone(timezone.utc)
        return tuple(
            sorted(
                (record for record in self._records.values() if record.expires_at <= current),
                key=lambda record: record.expires_at,
            )
        )

    def get(self, guild_id: int, member_id: int, role_id: int) -> RoleExpiration | None:
        return self._records.get(f"{guild_id}:{member_id}:{role_id}")

    def __len__(self) -> int:
        return len(self._records)
