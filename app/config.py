from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Config:
    bot_token: str
    admin_id: int
    database_path: Path
    shop_timezone: ZoneInfo
    cancellation_deadline_hours: int
    reminder_hours_before: int
    reminder_check_interval_seconds: int
    waitlist_offer_minutes: int


def load_config() -> Config:
    load_dotenv()

    bot_token = os.getenv("BOT_TOKEN", "").strip()
    admin_id_raw = os.getenv("ADMIN_ID", "").strip()
    database_path = Path(os.getenv("DATABASE_PATH", "data/barbershop.db")).expanduser()
    timezone_name = os.getenv("SHOP_TIMEZONE", "Europe/Moscow").strip()
    deadline_raw = os.getenv("CANCELLATION_DEADLINE_HOURS", "3").strip()
    reminder_hours_raw = os.getenv("REMINDER_HOURS_BEFORE", "24").strip()
    reminder_interval_raw = os.getenv("REMINDER_CHECK_INTERVAL_SECONDS", "60").strip()
    waitlist_offer_raw = os.getenv("WAITLIST_OFFER_MINUTES", "30").strip()

    if not bot_token:
        raise RuntimeError(
            "BOT_TOKEN is not set. Copy .env.example to .env and fill it in."
        )
    if not admin_id_raw:
        raise RuntimeError(
            "ADMIN_ID is not set. Copy .env.example to .env and fill it in."
        )

    try:
        admin_id = int(admin_id_raw)
    except ValueError as error:
        raise RuntimeError("ADMIN_ID must be an integer Telegram user ID.") from error

    try:
        cancellation_deadline_hours = int(deadline_raw)
        if cancellation_deadline_hours < 0:
            raise ValueError
    except ValueError as error:
        raise RuntimeError(
            "CANCELLATION_DEADLINE_HOURS must be a non-negative integer."
        ) from error

    reminder_hours_before = _positive_int(reminder_hours_raw, "REMINDER_HOURS_BEFORE")
    reminder_check_interval_seconds = _positive_int(
        reminder_interval_raw, "REMINDER_CHECK_INTERVAL_SECONDS"
    )
    waitlist_offer_minutes = _positive_int(waitlist_offer_raw, "WAITLIST_OFFER_MINUTES")

    try:
        shop_timezone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as error:
        raise RuntimeError(f"Unknown SHOP_TIMEZONE: {timezone_name}") from error

    return Config(
        bot_token=bot_token,
        admin_id=admin_id,
        database_path=database_path,
        shop_timezone=shop_timezone,
        cancellation_deadline_hours=cancellation_deadline_hours,
        reminder_hours_before=reminder_hours_before,
        reminder_check_interval_seconds=reminder_check_interval_seconds,
        waitlist_offer_minutes=waitlist_offer_minutes,
    )


def _positive_int(raw_value: str, name: str) -> int:
    try:
        value = int(raw_value)
        if value <= 0:
            raise ValueError
    except ValueError as error:
        raise RuntimeError(f"{name} must be a positive integer.") from error
    return value
