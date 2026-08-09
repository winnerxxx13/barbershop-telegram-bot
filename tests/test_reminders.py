import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from app.background.reminders import ReminderWorker
from app.database import Database
from app.models import Service
from app.services.appointments import repeat_booking_draft


class ReminderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp_directory.name) / "test.db")
        await self.database.initialize()
        self.service = (await self.database.get_services())[0]
        self.master = (await self.database.get_masters())[0]
        self.appointment = await self.database.create_appointment(
            telegram_id=100,
            service_id=self.service.id,
            master_id=self.master.id,
            appointment_date="2030-01-10",
            appointment_time="10:00",
            client_name="Reminder client",
            phone="+79991234567",
        )
        self.bot = AsyncMock()
        self.worker = ReminderWorker(
            self.bot,
            self.database,
            ZoneInfo("UTC"),
            hours_before=24,
            check_interval_seconds=60,
        )
        self.now = datetime(2030, 1, 9, 10, tzinfo=ZoneInfo("UTC"))

    async def asyncTearDown(self) -> None:
        self.temp_directory.cleanup()

    async def test_reminder_is_sent_and_persisted_only_once(self) -> None:
        await self.worker.run_once(self.now)
        restarted_worker = ReminderWorker(
            self.bot,
            self.database,
            ZoneInfo("UTC"),
            hours_before=24,
            check_interval_seconds=60,
        )
        await restarted_worker.run_once(self.now)

        self.bot.send_message.assert_awaited_once()
        stored = await self.database.get_appointment(self.appointment.id)
        self.assertIsNotNone(stored.reminder_sent_at)

    async def test_failed_reminder_can_be_retried(self) -> None:
        self.bot.send_message.side_effect = RuntimeError("Telegram unavailable")
        await self.worker.run_once(self.now)
        stored = await self.database.get_appointment(self.appointment.id)
        self.assertIsNone(stored.reminder_sent_at)

        self.bot.send_message.side_effect = None
        await self.worker.run_once(self.now)
        stored = await self.database.get_appointment(self.appointment.id)
        self.assertIsNotNone(stored.reminder_sent_at)

    async def test_attendance_confirmation_is_idempotent(self) -> None:
        confirmed = await self.database.confirm_attendance(
            self.appointment.id, telegram_id=100
        )
        repeated = await self.database.confirm_attendance(
            self.appointment.id, telegram_id=100
        )
        foreign = await self.database.confirm_attendance(
            self.appointment.id, telegram_id=999
        )

        self.assertIsNotNone(confirmed.attendance_confirmed_at)
        self.assertIsNone(repeated)
        self.assertIsNone(foreign)

    async def test_client_history_contains_only_completed_visits(self) -> None:
        await self.database.transition_appointment_status(
            self.appointment.id, "completed"
        )
        cancelled = await self.database.create_appointment(
            telegram_id=100,
            service_id=self.service.id,
            master_id=self.master.id,
            appointment_date="2030-01-10",
            appointment_time="11:00",
            client_name="Reminder client",
            phone="+79991234567",
        )
        await self.database.transition_appointment_status(cancelled.id, "cancelled")

        history = await self.database.get_client_history(100)

        self.assertEqual([self.appointment.id], [item.id for item in history])

    async def test_repeat_booking_uses_current_service_price(self) -> None:
        current_service = Service(
            id=self.service.id,
            name=self.service.name,
            price=self.service.price + 500,
            duration_minutes=self.service.duration_minutes,
        )

        draft = repeat_booking_draft(self.appointment, current_service)

        self.assertEqual(self.service.price + 500, draft["price"])


if __name__ == "__main__":
    unittest.main()
