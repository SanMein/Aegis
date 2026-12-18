from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from aegis.database import TicketDatabase


class TicketDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.database = TicketDatabase(self.root / "aegis.sqlite3", self.root / "tickets.json")
        await self.database.initialize()

    async def asyncTearDown(self) -> None:
        await self.database.close()
        self.temp_dir.cleanup()

    async def test_monthly_reset_preserves_ticket_registry(self) -> None:
        await self.database.add_ticket(101, "operator", "application", 201, "заявление-operator")
        self.assertEqual(await self.database.monthly_count(), 1)

        previous_count = await self.database.reset_monthly_count()

        self.assertEqual(previous_count, 1)
        self.assertEqual(await self.database.monthly_count(), 0)
        ticket = await self.database.get_ticket(201)
        self.assertIsNotNone(ticket)
        self.assertEqual(ticket["status"], "open")
        stats = await self.database.statistics()
        self.assertEqual(stats[:3], (1, 0, 1))

    async def test_status_changes_are_persisted(self) -> None:
        await self.database.add_ticket(102, "reviewer", "suggestion", 202, "идея-reviewer")

        await self.database.set_status(202, "closed")
        ticket = await self.database.get_ticket(202)

        self.assertEqual(ticket["status"], "closed")
        self.assertIsNotNone(ticket["closed_at"])
        self.assertEqual((await self.database.statistics())[:3], (0, 1, 1))

    async def test_legacy_json_is_imported_once(self) -> None:
        await self.database.close()
        (self.root / "aegis.sqlite3").unlink(missing_ok=True)
        (self.root / "aegis.sqlite3-wal").unlink(missing_ok=True)
        (self.root / "aegis.sqlite3-shm").unlink(missing_ok=True)
        last_reset = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        self.database.legacy_path.write_text(
            json.dumps(
                {
                    "count": 7,
                    "last_reset": last_reset,
                    "tickets": [
                        {
                            "user_id": "103",
                            "user_name": "legacy-user",
                            "ticket_type": "diplomacy",
                            "channel_id": "203",
                            "channel_name": "дипломатия-legacy-user",
                            "created_at": "2026-01-01 10:00:00",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.database = TicketDatabase(self.root / "aegis.sqlite3", self.root / "tickets.json")
        await self.database.initialize()

        ticket = await self.database.get_ticket(203)
        self.assertIsNotNone(ticket)
        self.assertEqual(ticket["user_name"], "legacy-user")
        self.assertEqual(await self.database.monthly_count(), 7)

        await self.database.close()
        self.database = TicketDatabase(self.root / "aegis.sqlite3", self.root / "tickets.json")
        await self.database.initialize()
        self.assertEqual(await self.database.monthly_count(), 7)


if __name__ == "__main__":
    unittest.main()
