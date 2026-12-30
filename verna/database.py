from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite
import discord

from .config import DATABASE_PATH, LEGACY_PREFIXES, LEGACY_TICKETS_FILE, TICKET_CATEGORY_ID, TICKET_TYPES

logger = logging.getLogger("verna.database")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def current_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


class TicketDatabase:
    def __init__(self, path: Path, legacy_path: Path):
        self.path = path
        self.legacy_path = legacy_path
        self.connection: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = await aiosqlite.connect(self.path)
        self.connection.row_factory = aiosqlite.Row
        await self.connection.execute("PRAGMA journal_mode=WAL")
        await self.connection.execute("PRAGMA foreign_keys=ON")
        await self.connection.execute("PRAGMA busy_timeout=5000")
        await self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                user_name TEXT NOT NULL,
                ticket_type TEXT NOT NULL,
                channel_id TEXT NOT NULL UNIQUE,
                channel_name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL,
                closed_at TEXT,
                deleted_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tickets_user_type_status
                ON tickets(user_id, ticket_type, status);
            CREATE INDEX IF NOT EXISTS idx_tickets_status
                ON tickets(status);
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        await self.connection.commit()
        await self._migrate_legacy_json()
        await self._ensure_month()
        logger.info("База данных готова: %s", self.path)

    async def _meta(self, key: str, default: str = "0") -> str:
        assert self.connection is not None
        async with self.connection.execute("SELECT value FROM metadata WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
        return str(row["value"]) if row else default

    async def _set_meta(self, key: str, value: str) -> None:
        assert self.connection is not None
        await self.connection.execute(
            "INSERT INTO metadata(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    async def _migrate_legacy_json(self) -> None:
        assert self.connection is not None
        if await self._meta("legacy_imported", "0") == "1":
            return
        imported_count = 0
        monthly_count = 0
        legacy_month = current_month()
        if self.legacy_path.exists():
            try:
                payload = json.loads(self.legacy_path.read_text(encoding="utf-8"))
                legacy_month = str(payload.get("last_reset", legacy_month))[:7]
                monthly_count = int(payload.get("count", 0))
                for item in payload.get("tickets", []):
                    channel_id = str(item.get("channel_id", "")).strip()
                    ticket_type = str(item.get("ticket_type", "")).strip()
                    user_id = str(item.get("user_id", "")).strip()
                    if not channel_id or not user_id or ticket_type not in {
                        "admin_complaint",
                        "op_complaint",
                        "application",
                        "suggestion",
                        "registration",
                        "diplomacy",
                    }:
                        continue
                    await self.connection.execute(
                        "INSERT OR IGNORE INTO tickets "
                        "(user_id, user_name, ticket_type, channel_id, channel_name, status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, 'open', ?)",
                        (
                            user_id,
                            str(item.get("user_name", "unknown")),
                            ticket_type,
                            channel_id,
                            str(item.get("channel_name", "")),
                            str(item.get("created_at", utc_now())),
                        ),
                    )
                    imported_count += 1
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                logger.exception("Не удалось импортировать старый файл тикетов")
                monthly_count = 0
                legacy_month = current_month()
        await self._set_meta("monthly_count", str(max(monthly_count, 0)))
        await self._set_meta("last_reset_month", legacy_month)
        await self._set_meta("legacy_imported", "1")
        await self.connection.commit()
        if imported_count:
            logger.info("Импортировано записей из tickets.json: %s", imported_count)

    async def _ensure_month(self) -> None:
        assert self.connection is not None
        month = current_month()
        if await self._meta("last_reset_month", month) != month:
            async with self.lock:
                await self._set_meta("monthly_count", "0")
                await self._set_meta("last_reset_month", month)
                await self.connection.commit()
            logger.info("Месячный счётчик обращений обновлён")

    async def monthly_count(self) -> int:
        assert self.connection is not None
        async with self.lock:
            month = current_month()
            if await self._meta("last_reset_month", month) != month:
                await self._set_meta("monthly_count", "0")
                await self._set_meta("last_reset_month", month)
                await self.connection.commit()
            return int(await self._meta("monthly_count", "0"))

    async def active_count(self, user_id: int, ticket_type: str) -> int:
        assert self.connection is not None
        async with self.lock:
            async with self.connection.execute(
                "SELECT COUNT(*) AS amount FROM tickets "
                "WHERE user_id = ? AND ticket_type = ? AND status IN ('open', 'closed')",
                (str(user_id), ticket_type),
            ) as cursor:
                row = await cursor.fetchone()
            return int(row["amount"])

    async def add_ticket(
        self,
        user_id: int,
        user_name: str,
        ticket_type: str,
        channel_id: int,
        channel_name: str,
    ) -> None:
        assert self.connection is not None
        async with self.lock:
            await self.connection.execute("BEGIN IMMEDIATE")
            try:
                await self.connection.execute(
                    "INSERT INTO tickets "
                    "(user_id, user_name, ticket_type, channel_id, channel_name, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 'open', ?)",
                    (str(user_id), user_name, ticket_type, str(channel_id), channel_name, utc_now()),
                )
                month = current_month()
                saved_month = await self._meta("last_reset_month", month)
                count = int(await self._meta("monthly_count", "0")) if saved_month == month else 0
                await self._set_meta("monthly_count", str(count + 1))
                await self._set_meta("last_reset_month", month)
                await self.connection.commit()
            except Exception:
                await self.connection.rollback()
                raise

    async def get_ticket(self, channel_id: int) -> dict[str, Any] | None:
        assert self.connection is not None
        async with self.lock:
            async with self.connection.execute(
                "SELECT * FROM tickets WHERE channel_id = ?",
                (str(channel_id),),
            ) as cursor:
                row = await cursor.fetchone()
            return dict(row) if row else None

    async def set_status(self, channel_id: int, status: str) -> None:
        assert self.connection is not None
        if status not in {"open", "closed", "deleted"}:
            raise ValueError("Недопустимый статус тикета")
        async with self.lock:
            if status == "closed":
                await self.connection.execute(
                    "UPDATE tickets SET status = ?, closed_at = ? WHERE channel_id = ?",
                    (status, utc_now(), str(channel_id)),
                )
            elif status == "deleted":
                await self.connection.execute(
                    "UPDATE tickets SET status = ?, deleted_at = ? WHERE channel_id = ?",
                    (status, utc_now(), str(channel_id)),
                )
            else:
                await self.connection.execute(
                    "UPDATE tickets SET status = ?, closed_at = NULL WHERE channel_id = ?",
                    (status, str(channel_id)),
                )
            await self.connection.commit()

    async def reset_monthly_count(self) -> int:
        assert self.connection is not None
        async with self.lock:
            previous = int(await self._meta("monthly_count", "0"))
            await self._set_meta("monthly_count", "0")
            await self._set_meta("last_reset_month", current_month())
            await self.connection.commit()
            return previous

    async def statistics(self) -> tuple[int, int, int, int]:
        assert self.connection is not None
        monthly = await self.monthly_count()
        async with self.lock:
            async with self.connection.execute(
                "SELECT "
                "SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS opened, "
                "SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) AS closed, "
                "COUNT(*) AS total FROM tickets"
            ) as cursor:
                row = await cursor.fetchone()
            return (
                int(row["opened"] or 0),
                int(row["closed"] or 0),
                int(row["total"] or 0),
                monthly,
            )

    async def _resolve_channel_owner(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        bot_user_id: int,
    ) -> discord.Member | None:
        owner_id: int | None = None
        topic_parts = [part.strip() for part in (channel.topic or "").split("|")]
        if len(topic_parts) >= 3 and topic_parts[0] in {"Aegis", "Verna"}:
            try:
                owner_id = int(topic_parts[2])
            except ValueError:
                owner_id = None
        if owner_id is None:
            for target in channel.overwrites:
                target_id = getattr(target, "id", None)
                if target_id is None or target_id in {guild.id, bot_user_id}:
                    continue
                if guild.get_role(target_id) is not None:
                    continue
                owner_id = target_id
                break
        if owner_id is None:
            return None
        owner = guild.get_member(owner_id)
        if owner is None:
            try:
                owner = await guild.fetch_member(owner_id)
            except discord.HTTPException:
                return None
        return owner

    async def reconcile_guild(self, guild: discord.Guild, bot_user_id: int) -> None:
        assert self.connection is not None
        async with self.lock:
            async with self.connection.execute(
                "SELECT channel_id, user_id, status FROM tickets WHERE status IN ('open', 'closed')"
            ) as cursor:
                rows = await cursor.fetchall()
            known_records = {str(row["channel_id"]): dict(row) for row in rows}
        live_channel_ids = {str(channel.id) for channel in guild.text_channels}
        for channel in guild.text_channels:
            if channel.category_id != TICKET_CATEGORY_ID:
                continue
            channel_key = str(channel.id)
            if channel_key in known_records:
                record = known_records[channel_key]
                owner = guild.get_member(int(record["user_id"]))
                if owner is None:
                    owner = await self._resolve_channel_owner(guild, channel, bot_user_id)
                if owner is not None:
                    observed_status = "closed" if channel.overwrites_for(owner).send_messages is False else "open"
                    if observed_status != record["status"]:
                        await self.set_status(channel.id, observed_status)
                continue
            topic_parts = [part.strip() for part in (channel.topic or "").split("|")]
            ticket_type = None
            if len(topic_parts) >= 2 and topic_parts[0] in {"Aegis", "Verna"} and topic_parts[1] in TICKET_TYPES:
                ticket_type = topic_parts[1]
            if ticket_type is None:
                ticket_type = next(
                    (
                        key
                        for key, prefixes in LEGACY_PREFIXES.items()
                        if any(channel.name.startswith(prefix) for prefix in prefixes)
                    ),
                    None,
                )
            if ticket_type is None:
                continue
            owner = await self._resolve_channel_owner(guild, channel, bot_user_id)
            if owner is None:
                continue
            status = "closed" if not channel.permissions_for(owner).send_messages else "open"
            created_at = utc_now()
            async with self.lock:
                await self.connection.execute(
                    "INSERT OR IGNORE INTO tickets "
                    "(user_id, user_name, ticket_type, channel_id, channel_name, status, created_at, closed_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(owner.id),
                        owner.name,
                        ticket_type,
                        str(channel.id),
                        channel.name,
                        status,
                        created_at,
                        created_at if status == "closed" else None,
                    ),
                )
                await self.connection.commit()
            logger.info("Восстановлена запись об активном тикете %s", channel.name)
        missing_ids = set(known_records) - live_channel_ids
        if missing_ids:
            async with self.lock:
                await self.connection.executemany(
                    "UPDATE tickets SET status = 'deleted', deleted_at = ? WHERE channel_id = ?",
                    [(utc_now(), channel_id) for channel_id in missing_ids],
                )
                await self.connection.commit()
            logger.info("Синхронизированы удалённые каналы: %s", len(missing_ids))

    async def close(self) -> None:
        if self.connection is not None:
            await self.connection.close()
            self.connection = None


database = TicketDatabase(DATABASE_PATH, LEGACY_TICKETS_FILE)
