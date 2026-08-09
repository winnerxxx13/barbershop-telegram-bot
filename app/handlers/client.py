from __future__ import annotations

import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.database import (
    Database,
    InvalidBookingSlotError,
    LateModificationError,
    SlotAlreadyBookedError,
)
from app.keyboards import (
    appointments_keyboard,
    cancel_confirmation_keyboard,
    cancel_flow_menu,
    confirmation_keyboard,
    dates_keyboard,
    main_menu,
    masters_keyboard,
    phone_menu,
    reschedule_confirmation_keyboard,
    services_keyboard,
    times_keyboard,
    waitlist_offer_keyboard,
)
from app.models import Appointment
from app.services.appointments import (
    modification_allowed,
    modification_deadline_message,
)
from app.services.booking import format_appointment, normalize_phone
from app.services.waitlist import notify_waitlist_for_release
from app.states import BookingStates, RescheduleStates

logger = logging.getLogger(__name__)
router = Router(name="client")


async def begin_booking(message: Message, state: FSMContext, db: Database) -> None:
    services = await db.get_services()
    if not services:
        await message.answer("Сейчас нет доступных услуг. Попробуйте позднее.")
        return
    await state.clear()
    await state.set_state(BookingStates.choosing_service)
    await message.answer(
        "Выберите услугу:",
        reply_markup=services_keyboard(services),
    )


@router.callback_query(BookingStates.choosing_service, F.data.startswith("service:"))
async def choose_service(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    await callback.answer()
    service_id = _callback_int(callback.data)
    service = await db.get_service(service_id)
    if service is None:
        await callback.message.answer(
            "Услуга больше недоступна. Начните запись заново."
        )
        await state.clear()
        return

    masters = await db.get_masters()
    if not masters:
        await callback.message.answer(
            "Сейчас нет доступных мастеров.", reply_markup=main_menu()
        )
        await state.clear()
        return

    await state.update_data(
        service_id=service.id,
        service_name=service.name,
        price=service.price,
        duration_minutes=service.duration_minutes,
    )
    await state.set_state(BookingStates.choosing_master)
    await callback.message.edit_text(
        f"Услуга: {service.name} — {service.price} ₽ "
        f"({service.duration_minutes} мин.)\n\nВыберите мастера:",
        reply_markup=masters_keyboard(masters),
    )


@router.callback_query(BookingStates.choosing_master, F.data.startswith("master:"))
async def choose_master(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    master_id = _callback_int(callback.data)
    master = await db.get_master(master_id)
    if master is None:
        await callback.message.answer(
            "Мастер больше недоступен. Начните запись заново."
        )
        await state.clear()
        return

    await state.update_data(master_id=master.id, master_name=master.name)
    data = await state.get_data()
    service_id = data.get("service_id")
    if not isinstance(service_id, int):
        await _expired_flow(callback.message, state)
        return
    now = datetime.now(shop_timezone)
    selectable_dates = await db.get_working_dates(
        master.id, service_id, now.date(), now
    )
    if not selectable_dates:
        await callback.message.answer(
            "У этого мастера нет свободного времени на ближайшие 14 дней. "
            "Выберите другого мастера.",
            reply_markup=masters_keyboard(await db.get_masters()),
        )
        return
    await state.set_state(BookingStates.choosing_date)
    await callback.message.edit_text(
        f"Мастер: {master.name}\n\nВыберите дату:",
        reply_markup=dates_keyboard(selectable_dates),
    )


@router.callback_query(BookingStates.choosing_date, F.data.startswith("date:"))
async def choose_date(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    selected_raw = callback.data.split(":", maxsplit=1)[1]
    try:
        selected_date = date.fromisoformat(selected_raw)
    except ValueError:
        await callback.message.answer("Некорректная дата. Начните запись заново.")
        await state.clear()
        return

    now = datetime.now(shop_timezone)
    data = await state.get_data()
    master_id = data.get("master_id")
    service_id = data.get("service_id")
    if not isinstance(master_id, int) or not isinstance(service_id, int):
        await _expired_flow(callback.message, state)
        return
    selectable_dates = await db.get_working_dates(
        master_id, service_id, now.date(), now
    )
    if selected_date not in selectable_dates:
        await callback.message.answer(
            "Эта дата уже недоступна. Выберите запись заново."
        )
        await state.clear()
        return

    slots = await db.get_available_slots(master_id, service_id, selected_date, now)
    if not slots:
        await state.update_data(appointment_date=selected_raw)
        await callback.message.edit_text(
            "На эту дату свободного времени нет.",
            reply_markup=waitlist_offer_keyboard(selected_date),
        )
        return

    await state.update_data(appointment_date=selected_raw)
    await state.set_state(BookingStates.choosing_time)
    await callback.message.edit_text(
        f"Дата: {selected_date:%d.%m.%Y}\n\nВыберите время:",
        reply_markup=times_keyboard(slots),
    )


@router.callback_query(BookingStates.choosing_time, F.data.startswith("time:"))
async def choose_time(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    selected_time = callback.data.split(":", maxsplit=1)[1]
    data = await state.get_data()
    try:
        master_id = int(data["master_id"])
        service_id = int(data["service_id"])
        selected_date = date.fromisoformat(data["appointment_date"])
    except (KeyError, TypeError, ValueError):
        await _expired_flow(callback.message, state)
        return

    now = datetime.now(shop_timezone)
    slots = await db.get_available_slots(master_id, service_id, selected_date, now)
    if selected_time not in slots:
        await callback.message.answer(
            "Этот слот уже недоступен. Выберите другое время."
        )
        if slots:
            await callback.message.edit_reply_markup(reply_markup=times_keyboard(slots))
        else:
            await state.set_state(BookingStates.choosing_date)
            await callback.message.edit_text(
                "Свободных слотов на эту дату больше нет. Выберите другую дату:",
                reply_markup=dates_keyboard(
                    await db.get_available_dates(master_id, service_id, now.date(), now)
                ),
            )
        return

    await state.update_data(appointment_time=selected_time)
    await state.set_state(BookingStates.entering_name)
    await callback.message.answer(
        "Введите ваше имя (от 2 до 50 символов):",
        reply_markup=cancel_flow_menu(),
    )


@router.message(BookingStates.entering_name)
async def enter_name(message: Message, state: FSMContext) -> None:
    name = (message.text or "").strip()
    if not 2 <= len(name) <= 50:
        await message.answer(
            "Имя должно содержать от 2 до 50 символов. Попробуйте ещё раз."
        )
        return
    await state.update_data(client_name=name)
    await state.set_state(BookingStates.entering_phone)
    await message.answer(
        "Отправьте номер кнопкой ниже или введите его вручную:",
        reply_markup=phone_menu(),
    )


@router.message(BookingStates.entering_phone)
async def enter_phone(message: Message, state: FSMContext) -> None:
    if message.contact:
        if message.contact.user_id and message.contact.user_id != message.from_user.id:
            await message.answer("Отправьте, пожалуйста, свой номер телефона.")
            return
        raw_phone = message.contact.phone_number
    else:
        raw_phone = message.text or ""

    phone = normalize_phone(raw_phone)
    if phone is None:
        await message.answer(
            "Не удалось распознать номер. Пример: +7 999 123-45-67. Попробуйте ещё раз."
        )
        return

    await state.update_data(phone=phone)
    data = await state.get_data()
    try:
        summary = _draft_summary(data)
    except KeyError:
        await state.clear()
        await message.answer(
            "Данные оформления устарели. Начните запись заново.",
            reply_markup=main_menu(),
        )
        return

    await state.set_state(BookingStates.confirming)
    await message.answer(
        "Проверьте данные записи:\n\n" + summary,
        reply_markup=confirmation_keyboard(),
    )


@router.callback_query(BookingStates.confirming, F.data == "booking:confirm")
async def confirm_booking(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    bot: Bot,
    admin_id: int,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    data = await state.get_data()
    try:
        appointment = await db.create_appointment(
            telegram_id=callback.from_user.id,
            service_id=int(data["service_id"]),
            master_id=int(data["master_id"]),
            appointment_date=data["appointment_date"],
            appointment_time=data["appointment_time"],
            client_name=data["client_name"],
            phone=data["phone"],
        )
    except (InvalidBookingSlotError, SlotAlreadyBookedError):
        now = datetime.now(shop_timezone)
        master_id = int(data.get("master_id", 0))
        service_id = int(data.get("service_id", 0))
        await state.set_state(BookingStates.choosing_date)
        await callback.message.edit_text(
            "К сожалению, этот слот только что заняли. Выберите дату и новое время:",
            reply_markup=dates_keyboard(
                await db.get_available_dates(master_id, service_id, now.date(), now)
            ),
        )
        return
    except (KeyError, TypeError, ValueError):
        await _expired_flow(callback.message, state)
        return

    waitlist_entry_id = data.get("waitlist_entry_id")
    if isinstance(waitlist_entry_id, int):
        await db.mark_waitlist_booked(waitlist_entry_id, callback.from_user.id)
    await state.clear()
    await callback.message.edit_text(
        "✅ Запись подтверждена!\n\n" + format_appointment(appointment)
    )
    await callback.message.answer("Ждём вас!", reply_markup=main_menu())
    await _notify_admin(
        bot,
        admin_id,
        "🆕 Новая запись\n\n" + format_appointment(appointment, include_client=True),
    )


@router.callback_query(BookingStates.confirming, F.data == "booking:abort")
async def abort_booking(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.clear()
    await callback.message.edit_text("Оформление записи отменено.")
    await callback.message.answer("Выберите действие:", reply_markup=main_menu())


async def send_client_appointments(
    message: Message, db: Database, shop_timezone: ZoneInfo
) -> None:
    now = datetime.now(shop_timezone)
    appointments = await db.get_client_appointments(
        message.from_user.id, now.date().isoformat(), now.strftime("%H:%M")
    )
    if not appointments:
        await message.answer("У вас нет активных записей.", reply_markup=main_menu())
        return
    text = "Ваши активные записи:\n\n" + "\n\n".join(
        format_appointment(item) for item in appointments
    )
    await message.answer(text, reply_markup=appointments_keyboard(appointments))


@router.callback_query(F.data.startswith("cancel:"))
async def request_cancellation(
    callback: CallbackQuery,
    db: Database,
    shop_timezone: ZoneInfo,
    cancellation_deadline_hours: int,
) -> None:
    await callback.answer()
    appointment_id = _callback_int(callback.data)
    appointment = await db.get_appointment(appointment_id)
    if (
        appointment is None
        or appointment.telegram_id != callback.from_user.id
        or appointment.status != "confirmed"
    ):
        await callback.message.answer(
            "Эту запись нельзя отменить или она уже отменена."
        )
        return
    if not modification_allowed(
        appointment, datetime.now(shop_timezone), cancellation_deadline_hours
    ):
        await callback.message.answer(
            modification_deadline_message(cancellation_deadline_hours)
        )
        return
    await callback.message.answer(
        "Отменить эту запись?\n\n" + format_appointment(appointment),
        reply_markup=cancel_confirmation_keyboard(appointment.id),
    )


@router.callback_query(F.data.startswith("cancel_confirm:"))
async def confirm_cancellation(
    callback: CallbackQuery,
    db: Database,
    bot: Bot,
    admin_id: int,
    shop_timezone: ZoneInfo,
    cancellation_deadline_hours: int,
    waitlist_offer_minutes: int,
) -> None:
    await callback.answer()
    appointment_id = _callback_int(callback.data)
    try:
        appointment = await db.cancel_appointment(
            appointment_id,
            callback.from_user.id,
            now=datetime.now(shop_timezone),
            deadline_hours=cancellation_deadline_hours,
        )
    except LateModificationError:
        await callback.message.edit_text(
            modification_deadline_message(cancellation_deadline_hours)
        )
        return
    if appointment is None:
        await callback.message.edit_text("Запись уже отменена или недоступна.")
        return
    await callback.message.edit_text(
        "Запись отменена. Освободившееся время снова доступно."
    )
    await callback.message.answer("Выберите действие:", reply_markup=main_menu())
    await notify_waitlist_for_release(
        bot,
        db,
        appointment,
        datetime.now(shop_timezone),
        waitlist_offer_minutes,
    )
    await _notify_admin(
        bot,
        admin_id,
        "❌ Клиент отменил запись\n\n"
        + format_appointment(appointment, include_client=True),
    )


@router.callback_query(F.data == "cancel_abort")
async def abort_cancellation(callback: CallbackQuery) -> None:
    await callback.answer("Отмена записи не выполнена")
    await callback.message.edit_text("Запись оставлена без изменений.")


@router.callback_query(F.data.startswith("reschedule:"))
async def begin_client_reschedule(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
    cancellation_deadline_hours: int,
) -> None:
    await callback.answer()
    appointment_id = _callback_int(callback.data)
    appointment = await db.get_appointment(appointment_id)
    if (
        appointment is None
        or appointment.telegram_id != callback.from_user.id
        or appointment.status != "confirmed"
    ):
        await callback.message.answer("Эта запись недоступна для переноса.")
        return
    now = datetime.now(shop_timezone)
    if not modification_allowed(appointment, now, cancellation_deadline_hours):
        await callback.message.answer(
            modification_deadline_message(cancellation_deadline_hours)
        )
        return
    await _start_reschedule(
        callback,
        state,
        db,
        appointment,
        now,
        admin_override=False,
    )


@router.callback_query(F.data.startswith("admin:reschedule:"))
async def begin_admin_reschedule(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    admin_id: int,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    if callback.from_user.id != admin_id:
        await callback.message.answer("Действие доступно только администратору.")
        return
    appointment_id = _callback_int(callback.data)
    appointment = await db.get_appointment(appointment_id)
    if appointment is None or appointment.status != "confirmed":
        await callback.message.answer("Активная запись не найдена.")
        return
    await _start_reschedule(
        callback,
        state,
        db,
        appointment,
        datetime.now(shop_timezone),
        admin_override=True,
    )


async def _start_reschedule(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    appointment: Appointment,
    now: datetime,
    *,
    admin_override: bool,
) -> None:
    dates = await db.get_available_dates(
        appointment.master_id,
        appointment.service_id,
        now.date(),
        now,
        exclude_appointment_id=appointment.id,
    )
    if not dates:
        await callback.message.answer("У мастера пока нет свободных дат для переноса.")
        return
    await state.clear()
    await state.set_state(RescheduleStates.choosing_date)
    await state.update_data(
        reschedule_appointment_id=appointment.id,
        service_id=appointment.service_id,
        master_id=appointment.master_id,
        old_date=appointment.appointment_date,
        old_time=appointment.appointment_time,
        admin_override=admin_override,
        actor_id=callback.from_user.id,
    )
    await callback.message.answer(
        "Выберите новую дату:", reply_markup=dates_keyboard(dates)
    )


@router.callback_query(RescheduleStates.choosing_date, F.data.startswith("date:"))
async def choose_reschedule_date(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
    admin_id: int,
) -> None:
    await callback.answer()
    data = await state.get_data()
    if not _reschedule_actor_allowed(callback.from_user.id, data, admin_id):
        await state.clear()
        await callback.message.answer("Сценарий переноса недоступен.")
        return
    selected_date = callback.data.split(":", maxsplit=1)[1]
    slots = await db.get_available_slots(
        int(data["master_id"]),
        int(data["service_id"]),
        date.fromisoformat(selected_date),
        datetime.now(shop_timezone),
        exclude_appointment_id=int(data["reschedule_appointment_id"]),
    )
    if not slots:
        await callback.answer(
            "Свободное время на эту дату закончилось", show_alert=True
        )
        return
    await state.update_data(new_date=selected_date)
    await state.set_state(RescheduleStates.choosing_time)
    await callback.message.edit_text(
        "Выберите новое время:", reply_markup=times_keyboard(slots)
    )


@router.callback_query(RescheduleStates.choosing_time, F.data.startswith("time:"))
async def choose_reschedule_time(
    callback: CallbackQuery, state: FSMContext, db: Database, admin_id: int
) -> None:
    await callback.answer()
    data = await state.get_data()
    if not _reschedule_actor_allowed(callback.from_user.id, data, admin_id):
        await state.clear()
        return
    new_time = callback.data.split(":", maxsplit=1)[1]
    await state.update_data(new_time=new_time)
    appointment = await db.get_appointment(int(data["reschedule_appointment_id"]))
    if appointment is None:
        await state.clear()
        await callback.message.edit_text("Запись больше не существует.")
        return
    await state.set_state(RescheduleStates.confirming)
    await callback.message.edit_text(
        "Проверьте перенос:\n\n"
        + format_appointment(appointment)
        + f"\n\nНовое время: {date.fromisoformat(data['new_date']):%d.%m.%Y} в {new_time}",
        reply_markup=reschedule_confirmation_keyboard(appointment.id),
    )


@router.callback_query(
    RescheduleStates.confirming, F.data.startswith("reschedule_confirm:")
)
async def confirm_reschedule(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    bot: Bot,
    admin_id: int,
    shop_timezone: ZoneInfo,
    cancellation_deadline_hours: int,
    waitlist_offer_minutes: int,
) -> None:
    await callback.answer()
    data = await state.get_data()
    if not _reschedule_actor_allowed(callback.from_user.id, data, admin_id):
        await state.clear()
        return
    appointment_id = _callback_int(callback.data)
    if appointment_id != int(data.get("reschedule_appointment_id", 0)):
        await _expired_flow(callback.message, state)
        return
    old = await db.get_appointment(appointment_id)
    try:
        updated = await db.reschedule_appointment(
            appointment_id,
            None if data["admin_override"] else callback.from_user.id,
            data["new_date"],
            data["new_time"],
            now=datetime.now(shop_timezone),
            deadline_hours=cancellation_deadline_hours,
            admin_override=bool(data["admin_override"]),
        )
    except LateModificationError:
        await state.clear()
        await callback.message.edit_text(
            modification_deadline_message(cancellation_deadline_hours)
        )
        return
    except (InvalidBookingSlotError, SlotAlreadyBookedError):
        await state.set_state(RescheduleStates.choosing_date)
        dates = await db.get_available_dates(
            int(data["master_id"]),
            int(data["service_id"]),
            datetime.now(shop_timezone).date(),
            datetime.now(shop_timezone),
            exclude_appointment_id=appointment_id,
        )
        await callback.message.edit_text(
            "Выбранный интервал уже недоступен. Выберите другую дату:",
            reply_markup=dates_keyboard(dates),
        )
        return
    if old is None or updated is None:
        await _expired_flow(callback.message, state)
        return
    await state.clear()
    await callback.message.edit_text(
        "✅ Запись перенесена.\n\n" + format_appointment(updated)
    )
    if data["admin_override"]:
        await _notify_admin(
            bot,
            updated.telegram_id,
            "Администратор перенёс вашу запись.\n\n" + format_appointment(updated),
        )
    else:
        await _notify_admin(
            bot,
            admin_id,
            "🔄 Клиент перенёс запись\n\n"
            + f"Было: {old.appointment_date} в {old.appointment_time}\n"
            + format_appointment(updated, include_client=True),
        )
    await notify_waitlist_for_release(
        bot,
        db,
        old,
        datetime.now(shop_timezone),
        waitlist_offer_minutes,
    )


@router.callback_query(RescheduleStates.confirming, F.data == "reschedule_abort")
async def abort_reschedule(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer("Перенос не выполнен")
    await state.clear()
    await callback.message.edit_text("Запись оставлена без изменений.")


def _reschedule_actor_allowed(user_id: int, data: dict, admin_id: int) -> bool:
    if user_id != data.get("actor_id"):
        return False
    return not data.get("admin_override") or user_id == admin_id


async def _notify_admin(bot: Bot, admin_id: int, text: str) -> None:
    try:
        await bot.send_message(admin_id, text)
    except Exception:
        logger.exception("Could not notify administrator %s", admin_id)


async def _expired_flow(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Данные оформления устарели. Начните запись заново.", reply_markup=main_menu()
    )


def _callback_int(data: str | None) -> int:
    if not data:
        raise ValueError("Callback data is missing")
    return int(data.rsplit(":", maxsplit=1)[1])


def _draft_summary(data: dict) -> str:
    selected_date = date.fromisoformat(data["appointment_date"])
    return "\n".join(
        [
            f"✂️ {data['service_name']} — {data['price']} ₽",
            f"⏱ Продолжительность: {data['duration_minutes']} мин.",
            f"👤 Мастер: {data['master_name']}",
            f"📅 {selected_date:%d.%m.%Y} в {data['appointment_time']}",
            f"🙋 Имя: {data['client_name']}",
            f"☎️ Телефон: {data['phone']}",
        ]
    )
