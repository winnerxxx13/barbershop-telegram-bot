import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path

from app.database import Database
from app.services.reporting import build_appointments_csv


class EngagementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp_directory = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temp_directory.name) / "test.db")
        await self.database.initialize()
        self.service = (await self.database.get_services())[0]
        self.master = (await self.database.get_masters())[0]

    async def asyncTearDown(self) -> None:
        self.temp_directory.cleanup()

    async def create_appointment(
        self, telegram_id: int, appointment_time: str = "10:00"
    ):
        return await self.database.create_appointment(
            telegram_id=telegram_id,
            service_id=self.service.id,
            master_id=self.master.id,
            appointment_date="2030-01-10",
            appointment_time=appointment_time,
            client_name=f"Client {telegram_id}",
            phone=f"+79990000{telegram_id:03d}",
        )

    async def test_waitlist_reacts_to_released_slot_without_reserving_it(self) -> None:
        booked = await self.create_appointment(telegram_id=100)
        first = await self.database.add_waitlist_entry(
            telegram_id=200,
            service_id=self.service.id,
            master_id=self.master.id,
            requested_date=booked.appointment_date,
            time_from="10:00",
            time_to="14:00",
        )
        second = await self.database.add_waitlist_entry(
            telegram_id=300,
            service_id=self.service.id,
            master_id=self.master.id,
            requested_date=booked.appointment_date,
            time_from="10:00",
            time_to="14:00",
        )
        released = await self.database.cancel_appointment(booked.id, 100)

        offered = await self.database.offer_waitlist_for_released_slot(
            released,
            datetime(2030, 1, 9, 9, tzinfo=UTC),
            offer_minutes=30,
        )

        self.assertEqual(first.id, offered.id)
        self.assertEqual("10:00", offered.offered_start_time)
        self.assertEqual("offered", offered.status)
        self.assertEqual(
            "active", (await self.database.get_waitlist_entry(second.id)).status
        )

        outsider = await self.create_appointment(telegram_id=400)
        self.assertEqual("confirmed", outsider.status)

    async def test_one_review_per_owned_completed_appointment(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)
        await self.database.transition_appointment_status(appointment.id, "completed")

        self.assertFalse(await self.database.add_review(appointment.id, 999, 5))
        self.assertTrue(await self.database.add_review(appointment.id, 100, 5))
        self.assertFalse(await self.database.add_review(appointment.id, 100, 4))
        self.assertTrue(
            await self.database.add_review_comment(
                appointment.id, 100, "Excellent service"
            )
        )
        reviews = await self.database.get_reviews()
        self.assertEqual(1, len(reviews))
        self.assertEqual(5, reviews[0].rating)

    async def test_review_request_marker_survives_restart(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)
        await self.database.transition_appointment_status(appointment.id, "completed")
        self.assertTrue(await self.database.mark_review_requested(appointment.id))

        restarted = Database(self.database.path)
        await restarted.initialize()

        self.assertFalse(await restarted.mark_review_requested(appointment.id))

    async def test_cancelled_booking_is_not_counted_as_revenue(self) -> None:
        completed = await self.create_appointment(telegram_id=100)
        cancelled = await self.create_appointment(
            telegram_id=200, appointment_time="11:00"
        )
        await self.database.transition_appointment_status(completed.id, "completed")
        await self.database.transition_appointment_status(cancelled.id, "cancelled")

        statistics = await self.database.get_statistics_data(date(2030, 1, 10))

        self.assertEqual(self.service.price, statistics["actual_revenue"])
        self.assertEqual(1, statistics["completed_count"])
        self.assertEqual(1, statistics["cancelled_count"])

    async def test_csv_has_excel_bom_and_required_data(self) -> None:
        appointment = await self.create_appointment(telegram_id=100)

        content = build_appointments_csv([appointment])
        decoded = content.decode("utf-8-sig")

        self.assertTrue(content.startswith(b"\xef\xbb\xbf"))
        self.assertIn("ID;Дата;Время начала;Время окончания", decoded)
        self.assertIn(appointment.service_name, decoded)
        self.assertIn(appointment.phone, decoded)


if __name__ == "__main__":
    unittest.main()
