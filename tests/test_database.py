import asyncio
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

import aiosqlite

from app.database import (
    Database,
    InvalidStatusTransitionError,
    LateModificationError,
    SlotAlreadyBookedError,
)
from app.migrations import BASELINE_SCHEMA, LATEST_SCHEMA_VERSION, get_schema_version


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp_directory.name) / "test.db")
        await self.database.initialize()
        self.service = (await self.database.get_services())[0]
        self.master = (await self.database.get_masters())[0]

    async def asyncTearDown(self) -> None:
        self.temp_directory.cleanup()

    async def create_appointment(self, telegram_id: int = 100):
        return await self.database.create_appointment(
            telegram_id=telegram_id,
            service_id=self.service.id,
            master_id=self.master.id,
            appointment_date="2030-01-10",
            appointment_time="10:00",
            client_name="Тестовый клиент",
            phone="+79991234567",
        )

    async def test_demo_data_is_created_idempotently(self) -> None:
        await self.database.initialize()
        self.assertEqual(3, len(await self.database.get_services()))
        self.assertEqual(3, len(await self.database.get_masters()))

    async def test_demo_services_have_real_durations(self) -> None:
        durations = {
            service.name: service.duration_minutes
            for service in await self.database.get_services()
        }
        self.assertEqual(60, durations["Мужская стрижка"])
        self.assertEqual(90, durations["Стрижка + борода"])
        self.assertEqual(30, durations["Оформление бороды"])

    async def test_same_master_and_slot_cannot_be_booked_twice(self) -> None:
        await self.create_appointment(telegram_id=100)
        with self.assertRaises(SlotAlreadyBookedError):
            await self.create_appointment(telegram_id=200)

    async def test_overlapping_intervals_cannot_be_booked(self) -> None:
        await self.create_appointment(telegram_id=100)
        with self.assertRaises(SlotAlreadyBookedError):
            await self.database.create_appointment(
                telegram_id=200,
                service_id=self.service.id,
                master_id=self.master.id,
                appointment_date="2030-01-10",
                appointment_time="10:30",
                client_name="Второй клиент",
                phone="+79990000002",
            )

    async def test_concurrent_overlapping_intervals_create_only_one(self) -> None:
        first = self.create_appointment(telegram_id=100)
        second = self.database.create_appointment(
            telegram_id=200,
            service_id=self.service.id,
            master_id=self.master.id,
            appointment_date="2030-01-10",
            appointment_time="10:30",
            client_name="Второй клиент",
            phone="+79990000002",
        )
        results = await asyncio.gather(first, second, return_exceptions=True)
        self.assertEqual(1, sum(not isinstance(item, Exception) for item in results))
        self.assertEqual(
            1, sum(isinstance(item, SlotAlreadyBookedError) for item in results)
        )

    async def test_break_and_shift_end_are_excluded_from_slots(self) -> None:
        selected_date = date(2030, 1, 7)  # Monday, Alexey works 10:00-20:00.
        now = datetime(2030, 1, 6, 12, tzinfo=UTC)
        slots = await self.database.get_available_slots(
            self.master.id, self.service.id, selected_date, now
        )
        self.assertNotIn("13:30", slots)
        self.assertNotIn("14:00", slots)
        self.assertIn("14:30", slots)
        self.assertNotIn("19:30", slots)

    async def test_weekend_and_time_off_are_not_available(self) -> None:
        sunday = date(2030, 1, 6)
        now = datetime(2030, 1, 5, 12, tzinfo=UTC)
        self.assertEqual(
            [],
            await self.database.get_available_slots(
                self.master.id, self.service.id, sunday, now
            ),
        )

        monday = date(2030, 1, 7)
        async with self.database._connect() as connection:
            await connection.execute(
                """
                INSERT INTO master_time_off(master_id, date, reason)
                VALUES (?, ?, ?)
                """,
                (self.master.id, monday.isoformat(), "Vacation"),
            )
            await connection.commit()
        self.assertEqual(
            [],
            await self.database.get_available_slots(
                self.master.id, self.service.id, monday, now
            ),
        )

    async def test_concurrent_booking_creates_only_one_appointment(self) -> None:
        results = await asyncio.gather(
            self.create_appointment(telegram_id=100),
            self.create_appointment(telegram_id=200),
            return_exceptions=True,
        )
        appointments = [item for item in results if not isinstance(item, Exception)]
        conflicts = [
            item for item in results if isinstance(item, SlotAlreadyBookedError)
        ]
        self.assertEqual(1, len(appointments))
        self.assertEqual(1, len(conflicts))

    async def test_cancelled_appointment_releases_slot(self) -> None:
        first = await self.create_appointment(telegram_id=100)
        cancelled = await self.database.cancel_appointment(first.id, telegram_id=100)
        self.assertIsNotNone(cancelled)
        self.assertEqual("cancelled", cancelled.status)

        second = await self.create_appointment(telegram_id=200)
        self.assertEqual("confirmed", second.status)

    async def test_user_cannot_cancel_another_users_appointment(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)
        result = await self.database.cancel_appointment(appointment.id, telegram_id=999)
        self.assertIsNone(result)
        stored = await self.database.get_appointment(appointment.id)
        self.assertEqual("confirmed", stored.status)

    async def test_reschedule_moves_booking_and_releases_old_slot(self) -> None:
        original = await self.create_appointment(telegram_id=100)
        updated = await self.database.reschedule_appointment(
            original.id,
            telegram_id=100,
            appointment_date="2030-01-11",
            appointment_time="10:30",
            now=datetime(2030, 1, 9, 12, tzinfo=UTC),
            deadline_hours=3,
        )
        self.assertEqual("2030-01-11", updated.appointment_date)
        self.assertEqual("10:30", updated.appointment_time)
        self.assertEqual("11:30", updated.appointment_end_time)

        replacement = await self.create_appointment(telegram_id=200)
        self.assertEqual("confirmed", replacement.status)

    async def test_failed_reschedule_keeps_original_slot(self) -> None:
        original = await self.create_appointment(telegram_id=100)
        await self.database.create_appointment(
            telegram_id=200,
            service_id=self.service.id,
            master_id=self.master.id,
            appointment_date="2030-01-10",
            appointment_time="11:00",
            client_name="Second client",
            phone="+79990000002",
        )
        with self.assertRaises(SlotAlreadyBookedError):
            await self.database.reschedule_appointment(
                original.id,
                telegram_id=100,
                appointment_date="2030-01-10",
                appointment_time="11:30",
                now=datetime(2030, 1, 9, 12, tzinfo=UTC),
                deadline_hours=3,
            )
        stored = await self.database.get_appointment(original.id)
        self.assertEqual("10:00", stored.appointment_time)
        self.assertEqual("confirmed", stored.status)

    async def test_client_cannot_modify_booking_after_deadline(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)
        now = datetime(2030, 1, 10, 8, tzinfo=UTC)
        with self.assertRaises(LateModificationError):
            await self.database.cancel_appointment(
                appointment.id,
                telegram_id=100,
                now=now,
                deadline_hours=3,
            )
        with self.assertRaises(LateModificationError):
            await self.database.reschedule_appointment(
                appointment.id,
                telegram_id=100,
                appointment_date="2030-01-11",
                appointment_time="10:00",
                now=now,
                deadline_hours=3,
            )
        stored = await self.database.get_appointment(appointment.id)
        self.assertEqual("confirmed", stored.status)
        self.assertEqual("2030-01-10", stored.appointment_date)

    async def test_admin_can_cancel_after_client_deadline(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)
        cancelled = await self.database.cancel_appointment(
            appointment.id,
            telegram_id=None,
            now=datetime(2030, 1, 10, 9, 30, tzinfo=UTC),
            deadline_hours=3,
            admin_override=True,
        )
        self.assertEqual("cancelled", cancelled.status)

    async def test_status_transitions_are_checked(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)
        completed = await self.database.transition_appointment_status(
            appointment.id, "completed"
        )
        self.assertEqual("completed", completed.status)
        with self.assertRaises(InvalidStatusTransitionError):
            await self.database.transition_appointment_status(
                appointment.id, "cancelled"
            )
        with self.assertRaises(InvalidStatusTransitionError):
            await self.database.transition_appointment_status(appointment.id, "unknown")


class MigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_database_is_backed_up_and_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temp_directory:
            path = Path(temp_directory) / "legacy.db"
            connection = await aiosqlite.connect(path)
            try:
                await connection.executescript(BASELINE_SCHEMA)
                await connection.execute(
                    "INSERT INTO services(name, price) VALUES ('Legacy service', 500)"
                )
                await connection.execute(
                    "INSERT INTO masters(name) VALUES ('Legacy master')"
                )
                await connection.execute(
                    """
                    INSERT INTO appointments(
                        telegram_id, service_id, master_id, appointment_date,
                        appointment_time, client_name, phone
                    ) VALUES (42, 1, 1, '2030-01-10', '10:00', 'Legacy', '+79990000000')
                    """
                )
                await connection.commit()
            finally:
                await connection.close()

            database = Database(path)
            await database.initialize()

            self.assertIsNotNone(database.last_backup_path)
            self.assertTrue(database.last_backup_path.exists())
            appointment = await database.get_appointment(1)
            self.assertIsNotNone(appointment)
            self.assertEqual("Legacy", appointment.client_name)
            self.assertEqual("11:00", appointment.appointment_end_time)
            async with database._connect() as migrated:
                self.assertEqual(
                    LATEST_SCHEMA_VERSION, await get_schema_version(migrated)
                )
                cursor = await migrated.execute(
                    """
                    SELECT name FROM sqlite_master
                    WHERE type = 'table' AND name IN ('reviews', 'waitlist_entries')
                    """
                )
                self.assertEqual(
                    {"reviews", "waitlist_entries"},
                    {row[0] for row in await cursor.fetchall()},
                )

    async def test_v2_database_upgrades_to_v3_without_losing_appointments(self) -> None:
        with tempfile.TemporaryDirectory() as temp_directory:
            path = Path(temp_directory) / "v2.db"
            database = Database(path)
            await database.initialize()
            service = (await database.get_services())[0]
            master = (await database.get_masters())[0]
            appointment = await database.create_appointment(
                telegram_id=42,
                service_id=service.id,
                master_id=master.id,
                appointment_date="2030-01-10",
                appointment_time="10:00",
                client_name="Migration client",
                phone="+79990000042",
            )
            async with database._connect() as connection:
                await connection.execute("DROP TABLE reviews")
                await connection.execute("DROP TABLE waitlist_entries")
                await connection.execute("PRAGMA user_version = 2")
                await connection.commit()

            upgraded = Database(path)
            await upgraded.initialize()

            self.assertIsNotNone(upgraded.last_backup_path)
            preserved = await upgraded.get_appointment(appointment.id)
            self.assertEqual("Migration client", preserved.client_name)
            async with upgraded._connect() as connection:
                self.assertEqual(
                    LATEST_SCHEMA_VERSION, await get_schema_version(connection)
                )


if __name__ == "__main__":
    unittest.main()
