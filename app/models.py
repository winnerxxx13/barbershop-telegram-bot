from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Service:
    id: int
    name: str
    price: int
    duration_minutes: int


@dataclass(frozen=True, slots=True)
class Master:
    id: int
    name: str


@dataclass(frozen=True, slots=True)
class Appointment:
    id: int
    telegram_id: int
    service_id: int
    service_name: str
    price: int
    master_id: int
    master_name: str
    appointment_date: str
    appointment_time: str
    appointment_end_time: str
    client_name: str
    phone: str
    status: str
    created_at: str
    attendance_confirmed_at: str | None
    reminder_sent_at: str | None
    review_requested_at: str | None
    rescheduled_at: str | None


@dataclass(frozen=True, slots=True)
class TimeInterval:
    start_time: str
    end_time: str


@dataclass(frozen=True, slots=True)
class DayAvailability:
    work_period: TimeInterval | None
    breaks: tuple[TimeInterval, ...]
    time_off: tuple[TimeInterval, ...]
    appointments: tuple[TimeInterval, ...]


@dataclass(frozen=True, slots=True)
class ClientSummary:
    id: int
    telegram_id: int
    name: str
    phone: str
    first_seen_at: str
    last_seen_at: str
    completed_count: int
    cancelled_count: int
    no_show_count: int


@dataclass(frozen=True, slots=True)
class WaitlistEntry:
    id: int
    telegram_id: int
    service_id: int
    service_name: str
    master_id: int
    master_name: str
    requested_date: str
    time_from: str
    time_to: str
    status: str
    offered_start_time: str | None
    offered_end_time: str | None
    offer_expires_at: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class Review:
    id: int
    appointment_id: int
    telegram_id: int
    master_id: int
    master_name: str
    rating: int
    comment: str | None
    created_at: str
