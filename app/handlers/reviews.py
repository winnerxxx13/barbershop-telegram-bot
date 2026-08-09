from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.database import Database
from app.keyboards import skip_review_comment_keyboard
from app.states import ReviewStates

router = Router(name="reviews")


@router.callback_query(F.data.startswith("review:rate:"))
async def rate_visit(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.message.answer("Некорректная оценка.")
        return
    try:
        appointment_id = int(parts[2])
        rating = int(parts[3])
    except ValueError:
        await callback.message.answer("Некорректная оценка.")
        return
    created = await db.add_review(appointment_id, callback.from_user.id, rating)
    if not created:
        await callback.message.answer(
            "Отзыв уже оставлен или эта завершённая запись вам не принадлежит."
        )
        return
    await state.set_state(ReviewStates.entering_comment)
    await state.update_data(
        review_appointment_id=appointment_id,
        review_actor_id=callback.from_user.id,
    )
    await callback.message.edit_text(
        f"Спасибо за оценку {rating} из 5! "
        "Напишите комментарий до 500 символов или пропустите.",
        reply_markup=skip_review_comment_keyboard(),
    )


@router.message(ReviewStates.entering_comment)
async def add_review_comment(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    if message.from_user.id != data.get("review_actor_id"):
        await state.clear()
        return
    comment = (message.text or "").strip()
    if not comment or len(comment) > 500:
        await message.answer("Комментарий должен содержать от 1 до 500 символов.")
        return
    await db.add_review_comment(
        int(data["review_appointment_id"]), message.from_user.id, comment
    )
    await state.clear()
    await message.answer("Спасибо! Отзыв сохранён.")


@router.callback_query(ReviewStates.entering_comment, F.data == "review:skip")
async def skip_review_comment(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    data = await state.get_data()
    if callback.from_user.id != data.get("review_actor_id"):
        await state.clear()
        return
    await state.clear()
    await callback.message.edit_text("Спасибо! Оценка сохранена.")
