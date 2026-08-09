import unittest
from datetime import UTC, date, datetime

from app.models import DayAvailability, TimeInterval
from app.services.booking import (
    all_time_slots,
    available_dates,
    available_time_slots,
    normalize_phone,
)


class BookingServiceTests(unittest.TestCase):
    def test_dates_cover_two_weeks_from_today(self) -> None:
        start = date(2026, 8, 9)
        dates = available_dates(start)
        self.assertEqual(14, len(dates))
        self.assertEqual(start, dates[0])
        self.assertEqual(date(2026, 8, 22), dates[-1])

    def test_slots_use_thirty_minute_step(self) -> None:
        slots = all_time_slots()
        self.assertEqual("10:00", slots[0])
        self.assertEqual("19:30", slots[-1])
        self.assertEqual(20, len(slots))

    def test_booked_and_past_slots_are_not_available(self) -> None:
        selected_date = date(2026, 8, 9)
        slots = available_time_slots(
            selected_date,
            DayAvailability(
                work_period=TimeInterval("10:00", "20:00"),
                breaks=(),
                time_off=(),
                appointments=(TimeInterval("15:00", "16:00"),),
            ),
            60,
            now=datetime(2026, 8, 9, 14, 30, tzinfo=UTC),
        )
        self.assertNotIn("14:00", slots)
        self.assertNotIn("15:00", slots)
        self.assertNotIn("15:30", slots)
        self.assertIn("16:00", slots)

    def test_service_must_fit_before_shift_end(self) -> None:
        slots = available_time_slots(
            date(2026, 8, 10),
            DayAvailability(TimeInterval("10:00", "20:00"), (), (), ()),
            90,
            now=datetime(2026, 8, 9, 14, 30, tzinfo=UTC),
        )
        self.assertIn("18:30", slots)
        self.assertNotIn("19:00", slots)

    def test_phone_is_normalized(self) -> None:
        self.assertEqual("+79991234567", normalize_phone("8 (999) 123-45-67"))
        self.assertEqual("+79991234567", normalize_phone("7 999 123 45 67"))
        self.assertIsNone(normalize_phone("123"))
        self.assertIsNone(normalize_phone("not a phone"))


if __name__ == "__main__":
    unittest.main()
