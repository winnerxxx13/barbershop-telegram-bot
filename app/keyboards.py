from __future__ import annotations

from datetime import date

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.models import Appointment, Master, Service

BOOK_BUTTON = "Записаться"
SERVICES_BUTTON = "Услуги и цены"
MY_APPOINTMENTS_BUTTON = "Моя запись"
HISTORY_BUTTON = "История посещений"
CANCEL_FLOW_BUTTON = "Отменить оформление"


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BOOK_BUTTON)],
            [
                KeyboardButton(text=SERVICES_BUTTON),
                KeyboardButton(text=MY_APPOINTMENTS_BUTTON),
            ],
            [KeyboardButton(text=HISTORY_BUTTON)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие",
    )


def cancel_flow_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=CANCEL_FLOW_BUTTON)]],
        resize_keyboard=True,
    )


def phone_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Отправить номер", request_contact=True)],
            [KeyboardButton(text=CANCEL_FLOW_BUTTON)],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def services_keyboard(services: list[Service]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for service in services:
        builder.button(
            text=(
                f"{service.name} — {service.price} ₽, {service.duration_minutes} мин."
            ),
            callback_data=f"service:{service.id}",
        )
    builder.adjust(1)
    return builder.as_markup()


def masters_keyboard(masters: list[Master]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for master in masters:
        builder.button(text=master.name, callback_data=f"master:{master.id}")
    builder.adjust(1)
    return builder.as_markup()


def dates_keyboard(dates: list[date]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    weekdays = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    for item in dates:
        builder.button(
            text=f"{weekdays[item.weekday()]}, {item:%d.%m}",
            callback_data=f"date:{item.isoformat()}",
        )
    builder.adjust(2)
    return builder.as_markup()


def times_keyboard(times: list[str]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for item in times:
        builder.button(text=item, callback_data=f"time:{item}")
    builder.adjust(3)
    return builder.as_markup()


def confirmation_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить", callback_data="booking:confirm"
                )
            ],
            [InlineKeyboardButton(text="❌ Отменить", callback_data="booking:abort")],
        ]
    )


def appointments_keyboard(appointments: list[Appointment]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for appointment in appointments:
        builder.button(
            text=f"Отменить запись #{appointment.id}",
            callback_data=f"cancel:{appointment.id}",
        )
        builder.button(
            text=f"Перенести запись #{appointment.id}",
            callback_data=f"reschedule:{appointment.id}",
        )
    builder.adjust(2)
    return builder.as_markup()


def reschedule_confirmation_keyboard(appointment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Подтвердить перенос",
                    callback_data=f"reschedule_confirm:{appointment_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ Не переносить", callback_data="reschedule_abort"
                )
            ],
        ]
    )


def admin_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Сегодня", callback_data="admin:list:today"),
                InlineKeyboardButton(
                    text="Ближайшие", callback_data="admin:list:upcoming"
                ),
            ],
            [InlineKeyboardButton(text="Найти запись", callback_data="admin:find")],
            [InlineKeyboardButton(text="Клиенты", callback_data="admin:clients")],
            [
                InlineKeyboardButton(text="Статистика", callback_data="admin:stats"),
                InlineKeyboardButton(text="Отзывы", callback_data="admin:reviews"),
            ],
            [
                InlineKeyboardButton(
                    text="Лист ожидания", callback_data="admin:waitlist"
                ),
                InlineKeyboardButton(text="Экспорт CSV", callback_data="admin:export"),
            ],
        ]
    )


def admin_appointment_keyboard(appointment: Appointment) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Клиент пришёл",
                    callback_data=f"admin:status:completed:{appointment.id}",
                ),
                InlineKeyboardButton(
                    text="🚫 Не пришёл",
                    callback_data=f"admin:status:no_show:{appointment.id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="❌ Отменить",
                    callback_data=f"admin:status:cancelled:{appointment.id}",
                ),
                InlineKeyboardButton(
                    text="🔄 Перенести",
                    callback_data=f"admin:reschedule:{appointment.id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="Написать клиенту",
                    url=f"tg://user?id={appointment.telegram_id}",
                )
            ],
        ]
    )


def reminder_keyboard(appointment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Я приду", callback_data=f"attend:{appointment_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Перенести", callback_data=f"reschedule:{appointment_id}"
                ),
                InlineKeyboardButton(
                    text="❌ Отменить", callback_data=f"cancel:{appointment_id}"
                ),
            ],
        ]
    )


def history_keyboard(appointments: list[Appointment]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for appointment in appointments:
        builder.button(
            text=f"Повторить запись #{appointment.id}",
            callback_data=f"repeat:{appointment.id}",
        )
    builder.adjust(1)
    return builder.as_markup()


def admin_clients_keyboard(clients: list) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for client in clients:
        builder.button(
            text=f"{client.name} · {client.phone}",
            callback_data=f"admin:client:{client.telegram_id}",
        )
    builder.adjust(1)
    return builder.as_markup()


def waitlist_offer_keyboard(selected_date: date) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Сообщить, если время освободится",
                    callback_data=f"waitlist:date:{selected_date.isoformat()}",
                )
            ]
        ]
    )


def waitlist_ranges_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Утро 10:00–14:00",
                    callback_data="waitlist:range:10:00:14:00",
                )
            ],
            [
                InlineKeyboardButton(
                    text="День 14:00–17:00",
                    callback_data="waitlist:range:14:00:17:00",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Вечер 17:00–20:00",
                    callback_data="waitlist:range:17:00:20:00",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Любое время 10:00–20:00",
                    callback_data="waitlist:range:10:00:20:00",
                )
            ],
        ]
    )


def waitlist_booking_keyboard(entry_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Записаться на освободившееся время",
                    callback_data=f"waitlist:book:{entry_id}",
                )
            ]
        ]
    )


def review_rating_keyboard(appointment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"{rating} ⭐",
                    callback_data=f"review:rate:{appointment_id}:{rating}",
                )
                for rating in range(1, 6)
            ]
        ]
    )


def skip_review_comment_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Без комментария", callback_data="review:skip")]
        ]
    )


def export_period_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="7 дней", callback_data="admin:export:7"),
                InlineKeyboardButton(text="30 дней", callback_data="admin:export:30"),
            ],
            [InlineKeyboardButton(text="Всё время", callback_data="admin:export:all")],
        ]
    )


def cancel_confirmation_keyboard(appointment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, отменить",
                    callback_data=f"cancel_confirm:{appointment_id}",
                )
            ],
            [InlineKeyboardButton(text="Нет", callback_data="cancel_abort")],
        ]
    )
