from aiogram.fsm.state import State, StatesGroup


class BookingStates(StatesGroup):
    choosing_service = State()
    choosing_master = State()
    choosing_date = State()
    choosing_time = State()
    entering_name = State()
    entering_phone = State()
    confirming = State()


class RescheduleStates(StatesGroup):
    choosing_date = State()
    choosing_time = State()
    confirming = State()


class AdminStates(StatesGroup):
    finding_appointment = State()


class WaitlistStates(StatesGroup):
    choosing_range = State()


class ReviewStates(StatesGroup):
    entering_comment = State()
