from __future__ import annotations

import csv
import io

from app.models import Appointment


def build_appointments_csv(appointments: list[Appointment]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=";")
    writer.writerow(
        [
            "ID",
            "Дата",
            "Время начала",
            "Время окончания",
            "Услуга",
            "Цена",
            "Мастер",
            "Клиент",
            "Телефон",
            "Статус",
            "Дата создания",
        ]
    )
    for item in appointments:
        writer.writerow(
            [
                item.id,
                item.appointment_date,
                item.appointment_time,
                item.appointment_end_time,
                item.service_name,
                item.price,
                item.master_name,
                item.client_name,
                item.phone,
                item.status,
                item.created_at,
            ]
        )
    return stream.getvalue().encode("utf-8-sig")


def format_statistics(data: dict) -> str:
    popular = data.get("popular_services") or []
    masters = data.get("masters") or []
    popular_text = (
        "\n".join(f"• {item['name']}: {item['count']}" for item in popular)
        or "• пока нет завершённых записей"
    )
    master_text = (
        "\n".join(
            f"• {item['name']}: {item['booking_count']} записей, "
            f"оценка {item['average_rating'] if item['average_rating'] is not None else '—'}"
            for item in masters
        )
        or "• данных нет"
    )
    return (
        "Статистика барбершопа\n\n"
        f"Записей сегодня: {data.get('today_count') or 0}\n"
        f"Записей за 7 дней: {data.get('last_7_count') or 0}\n"
        f"Записей за 30 дней: {data.get('last_30_count') or 0}\n"
        f"Завершено за 30 дней: {data.get('completed_count') or 0}\n"
        f"Отменено за 30 дней: {data.get('cancelled_count') or 0}\n"
        f"Неявок за 30 дней: {data.get('no_show_count') or 0}\n"
        f"Ожидаемая выручка по будущим записям: "
        f"{data.get('projected_revenue') or 0} ₽\n"
        f"Фактическая выручка за 30 дней: {data.get('actual_revenue') or 0} ₽\n\n"
        f"Популярные услуги:\n{popular_text}\n\n"
        f"Загрузка и оценки мастеров:\n{master_text}"
    )
