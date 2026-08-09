from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.models import Appointment, Service


def appointment_starts_at(appointment: Appointment, now: datetime) -> datetime:
    return datetime.combine(
        date.fromisoformat(appointment.appointment_date),
        time.fromisoformat(appointment.appointment_time),
        tzinfo=now.tzinfo,
    )


def modification_allowed(
    appointment: Appointment, now: datetime, deadline_hours: int
) -> bool:
    return appointment_starts_at(appointment, now) - now >= timedelta(
        hours=deadline_hours
    )


def modification_deadline_message(deadline_hours: int) -> str:
    return (
        "Самостоятельная отмена и перенос доступны не позднее чем за "
        f"{deadline_hours} ч. до визита. Свяжитесь с администратором барбершопа."
    )


def repeat_booking_draft(previous: Appointment, current_service: Service) -> dict:
    if previous.service_id != current_service.id:
        raise ValueError("Service does not match the previous appointment.")
    return {
        "service_id": current_service.id,
        "service_name": current_service.name,
        "price": current_service.price,
        "duration_minutes": current_service.duration_minutes,
    }
