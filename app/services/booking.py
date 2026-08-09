from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from app.models import Appointment, DayAvailability, TimeInterval

BOOKING_DAYS_AHEAD = 14
SLOT_STEP_MINUTES = 30
PHONE_PATTERN = re.compile(r"^\+?[0-9]{10,15}$")


def available_dates(today: date) -> list[date]:
    return [today + timedelta(days=offset) for offset in range(BOOKING_DAYS_AHEAD)]


def all_time_slots(start_time: str = "10:00", end_time: str = "20:00") -> list[str]:
    current = datetime.combine(date.min, time.fromisoformat(start_time))
    end = datetime.combine(date.min, time.fromisoformat(end_time))
    result: list[str] = []
    while current < end:
        result.append(current.strftime("%H:%M"))
        current += timedelta(minutes=SLOT_STEP_MINUTES)
    return result


def available_time_slots(
    appointment_date: date,
    availability: DayAvailability,
    duration_minutes: int,
    now: datetime,
) -> list[str]:
    if now.tzinfo is None:
        raise ValueError("now must contain timezone information")
    if availability.work_period is None:
        return []

    result: list[str] = []
    work_period = availability.work_period
    blocked = availability.breaks + availability.time_off + availability.appointments
    for slot in all_time_slots(work_period.start_time, work_period.end_time):
        slot_datetime = datetime.combine(
            appointment_date,
            time.fromisoformat(slot),
            tzinfo=now.tzinfo,
        )
        end_datetime = slot_datetime + timedelta(minutes=duration_minutes)
        work_end = datetime.combine(
            appointment_date,
            time.fromisoformat(work_period.end_time),
            tzinfo=now.tzinfo,
        )
        if slot_datetime <= now or end_datetime > work_end:
            continue
        candidate = TimeInterval(slot, end_datetime.strftime("%H:%M"))
        if not any(intervals_overlap(candidate, interval) for interval in blocked):
            result.append(slot)
    return result


def intervals_overlap(first: TimeInterval, second: TimeInterval) -> bool:
    return first.start_time < second.end_time and first.end_time > second.start_time


def normalize_phone(value: str) -> str | None:
    compact = re.sub(r"[\s()\-]", "", value.strip())
    if compact.startswith("8") and len(compact) == 11:
        compact = "+7" + compact[1:]
    elif compact.startswith("7") and len(compact) == 11:
        compact = "+" + compact
    if not PHONE_PATTERN.fullmatch(compact):
        return None
    return compact


def format_appointment(
    appointment: Appointment, *, include_client: bool = False
) -> str:
    appointment_date = date.fromisoformat(appointment.appointment_date)
    lines = [
        (
            f"📅 {appointment_date:%d.%m.%Y}, "
            f"{appointment.appointment_time}–{appointment.appointment_end_time}"
        ),
        f"✂️ {appointment.service_name} — {appointment.price} ₽",
        f"👤 Мастер: {appointment.master_name}",
    ]
    if include_client:
        lines.extend(
            [
                f"🙋 Клиент: {appointment.client_name}",
                f"☎️ Телефон: {appointment.phone}",
                f"🆔 Запись: #{appointment.id}",
            ]
        )
    return "\n".join(lines)
