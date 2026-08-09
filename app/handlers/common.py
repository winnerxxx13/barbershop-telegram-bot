from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.database import Database
from app.keyboards import (
    BOOK_BUTTON,
    CANCEL_FLOW_BUTTON,
    HISTORY_BUTTON,
    MY_APPOINTMENTS_BUTTON,
    SERVICES_BUTTON,
    main_menu,
)

router = Router(name="common")


@router.message(CommandStart())
async def start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Добро пожаловать в барбершоп! Здесь можно выбрать услугу, мастера и удобное время.",
        reply_markup=main_menu(),
    )


@router.message(Command("cancel"))
@router.message(F.text == CANCEL_FLOW_BUTTON)
async def cancel_booking_flow(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Оформление записи отменено.", reply_markup=main_menu())


@router.message(F.text == SERVICES_BUTTON)
async def show_services(message: Message, db: Database) -> None:
    services = await db.get_services()
    if not services:
        await message.answer("Список услуг временно недоступен.")
        return
    text = "Услуги и цены:\n\n" + "\n".join(
        f"• {service.name} — {service.price} ₽ ({service.duration_minutes} мин.)"
        for service in services
    )
    await message.answer(text)


@router.message(F.text == MY_APPOINTMENTS_BUTTON)
@router.message(Command("my_booking"))
async def show_my_appointments(
    message: Message, db: Database, shop_timezone: ZoneInfo
) -> None:
    from app.handlers.client import send_client_appointments

    await send_client_appointments(message, db, shop_timezone)


@router.message(F.text == HISTORY_BUTTON)
@router.message(Command("history"))
async def show_history(message: Message, db: Database) -> None:
    from app.handlers.history import send_client_history

    await send_client_history(message, db)


@router.message(F.text == BOOK_BUTTON)
@router.message(Command("book"))
async def start_booking_from_menu(
    message: Message, state: FSMContext, db: Database
) -> None:
    from app.handlers.client import begin_booking

    await begin_booking(message, state, db)
