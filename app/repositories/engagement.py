from __future__ import annotations

from datetime import date, datetime, time, timedelta

import aiosqlite

from app.models import Appointment, Review, WaitlistEntry
from app.services.booking import available_time_slots


class EngagementRepositoryMixin:
    async def add_waitlist_entry(
        self,
        *,
        telegram_id: int,
        service_id: int,
        master_id: int,
        requested_date: str,
        time_from: str,
        time_to: str,
    ) -> WaitlistEntry:
        async with self._connect() as connection:
            cursor = await connection.execute(
                "SELECT id FROM clients WHERE telegram_id = ?", (telegram_id,)
            )
            client_row = await cursor.fetchone()
            client_id = int(client_row[0]) if client_row else None
            try:
                cursor = await connection.execute(
                    """
                    INSERT INTO waitlist_entries(
                        client_id, telegram_id, service_id, master_id,
                        requested_date, time_from, time_to
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        client_id,
                        telegram_id,
                        service_id,
                        master_id,
                        requested_date,
                        time_from,
                        time_to,
                    ),
                )
                entry_id = int(cursor.lastrowid)
                await connection.commit()
            except aiosqlite.IntegrityError:
                await connection.rollback()
                cursor = await connection.execute(
                    """
                    SELECT id FROM waitlist_entries
                    WHERE telegram_id = ? AND service_id = ? AND master_id = ?
                      AND requested_date = ? AND time_from = ? AND time_to = ?
                      AND status IN ('active', 'offered')
                    """,
                    (
                        telegram_id,
                        service_id,
                        master_id,
                        requested_date,
                        time_from,
                        time_to,
                    ),
                )
                entry_id = int((await cursor.fetchone())[0])
        entry = await self.get_waitlist_entry(entry_id)
        if entry is None:
            raise RuntimeError("Waitlist entry could not be loaded.")
        return entry

    async def offer_waitlist_for_released_slot(
        self,
        appointment: Appointment,
        now: datetime,
        offer_minutes: int,
    ) -> WaitlistEntry | None:
        async with self._connect() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            await connection.execute(
                """
                UPDATE waitlist_entries
                SET status = 'expired'
                WHERE status = 'offered' AND offer_expires_at <= ?
                """,
                (now.isoformat(),),
            )
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                """
                SELECT w.*, s.duration_minutes
                FROM waitlist_entries AS w
                JOIN services AS s ON s.id = w.service_id AND s.is_active = 1
                WHERE w.master_id = ? AND w.requested_date = ?
                  AND w.status = 'active'
                  AND w.time_from <= ? AND w.time_to > ?
                ORDER BY w.created_at, w.id
                """,
                (
                    appointment.master_id,
                    appointment.appointment_date,
                    appointment.appointment_time,
                    appointment.appointment_time,
                ),
            )
            candidates = await cursor.fetchall()
            selected = None
            selected_end = None
            selected_date = date.fromisoformat(appointment.appointment_date)
            for row in candidates:
                candidate_end = _add_minutes(
                    appointment.appointment_time, row["duration_minutes"]
                )
                if (
                    candidate_end > appointment.appointment_end_time
                    or candidate_end > row["time_to"]
                ):
                    continue
                availability = await self._get_day_availability(
                    connection, appointment.master_id, selected_date
                )
                slots = available_time_slots(
                    selected_date, availability, row["duration_minutes"], now
                )
                if appointment.appointment_time not in slots:
                    continue
                selected = row
                selected_end = candidate_end
                break
            if selected is None:
                await connection.commit()
                return None
            expires_at = now + timedelta(minutes=offer_minutes)
            await connection.execute(
                """
                UPDATE waitlist_entries
                SET status = 'offered', offered_start_time = ?,
                    offered_end_time = ?, offer_expires_at = ?
                WHERE id = ? AND status = 'active'
                """,
                (
                    appointment.appointment_time,
                    selected_end,
                    expires_at.isoformat(),
                    selected["id"],
                ),
            )
            await connection.commit()
            entry_id = int(selected["id"])
        return await self.get_waitlist_entry(entry_id)

    async def get_waitlist_entry(self, entry_id: int) -> WaitlistEntry | None:
        query = self._waitlist_select() + " WHERE w.id = ?"
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, (entry_id,))
            row = await cursor.fetchone()
        return WaitlistEntry(**dict(row)) if row else None

    async def get_waitlist_entries(self, limit: int = 50) -> list[WaitlistEntry]:
        query = (
            self._waitlist_select()
            + """
            WHERE w.status IN ('active', 'offered')
            ORDER BY w.requested_date, w.time_from LIMIT ?
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, (limit,))
            rows = await cursor.fetchall()
        return [WaitlistEntry(**dict(row)) for row in rows]

    async def mark_waitlist_booked(self, entry_id: int, telegram_id: int) -> bool:
        async with self._connect() as connection:
            cursor = await connection.execute(
                """
                UPDATE waitlist_entries SET status = 'booked'
                WHERE id = ? AND telegram_id = ? AND status = 'offered'
                """,
                (entry_id, telegram_id),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def reset_waitlist_offer(self, entry_id: int) -> None:
        async with self._connect() as connection:
            await connection.execute(
                """
                UPDATE waitlist_entries
                SET status = 'active', offered_start_time = NULL,
                    offered_end_time = NULL, offer_expires_at = NULL
                WHERE id = ? AND status = 'offered'
                """,
                (entry_id,),
            )
            await connection.commit()

    async def add_review(
        self, appointment_id: int, telegram_id: int, rating: int
    ) -> bool:
        if rating not in range(1, 6):
            return False
        async with self._connect() as connection:
            try:
                cursor = await connection.execute(
                    """
                    INSERT INTO reviews(
                        appointment_id, telegram_id, master_id, rating
                    )
                    SELECT id, telegram_id, master_id, ?
                    FROM appointments
                    WHERE id = ? AND telegram_id = ? AND status = 'completed'
                    """,
                    (rating, appointment_id, telegram_id),
                )
                await connection.commit()
                return cursor.rowcount == 1
            except aiosqlite.IntegrityError:
                await connection.rollback()
                return False

    async def add_review_comment(
        self, appointment_id: int, telegram_id: int, comment: str
    ) -> bool:
        async with self._connect() as connection:
            cursor = await connection.execute(
                """
                UPDATE reviews SET comment = ?
                WHERE appointment_id = ? AND telegram_id = ? AND comment IS NULL
                """,
                (comment, appointment_id, telegram_id),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def mark_review_requested(self, appointment_id: int) -> bool:
        async with self._connect() as connection:
            cursor = await connection.execute(
                """
                UPDATE appointments SET review_requested_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'completed'
                  AND review_requested_at IS NULL
                """,
                (appointment_id,),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def get_reviews(self, limit: int = 50) -> list[Review]:
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                """
                SELECT r.id, r.appointment_id, r.telegram_id, r.master_id,
                       m.name AS master_name, r.rating, r.comment, r.created_at
                FROM reviews AS r
                JOIN masters AS m ON m.id = r.master_id
                ORDER BY r.created_at DESC LIMIT ?
                """,
                (limit,),
            )
            rows = await cursor.fetchall()
        return [Review(**dict(row)) for row in rows]

    async def get_appointments_for_period(
        self, start_date: str | None, end_date: str | None
    ) -> list[Appointment]:
        query = self._appointment_select()
        parameters: tuple[object, ...] = ()
        if start_date is not None and end_date is not None:
            query += " WHERE a.appointment_date BETWEEN ? AND ?"
            parameters = (start_date, end_date)
        query += " ORDER BY a.appointment_date, a.appointment_time"
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, parameters)
            rows = await cursor.fetchall()
        return [Appointment(**dict(row)) for row in rows]

    async def get_statistics_data(self, today: date) -> dict:
        start_7 = (today - timedelta(days=6)).isoformat()
        start_30 = (today - timedelta(days=29)).isoformat()
        today_iso = today.isoformat()
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                """
                SELECT
                    SUM(CASE WHEN appointment_date = ? THEN 1 ELSE 0 END)
                        AS today_count,
                    SUM(CASE WHEN appointment_date BETWEEN ? AND ? THEN 1 ELSE 0 END)
                        AS last_7_count,
                    SUM(CASE WHEN appointment_date BETWEEN ? AND ? THEN 1 ELSE 0 END)
                        AS last_30_count,
                    SUM(CASE WHEN appointment_date BETWEEN ? AND ?
                                  AND status = 'completed' THEN 1 ELSE 0 END)
                        AS completed_count,
                    SUM(CASE WHEN appointment_date BETWEEN ? AND ?
                                  AND status = 'cancelled' THEN 1 ELSE 0 END)
                        AS cancelled_count,
                    SUM(CASE WHEN appointment_date BETWEEN ? AND ?
                                  AND status = 'no_show' THEN 1 ELSE 0 END)
                        AS no_show_count,
                    SUM(CASE WHEN status = 'confirmed' AND appointment_date >= ?
                             THEN price_snapshot ELSE 0 END)
                        AS projected_revenue,
                    SUM(CASE WHEN appointment_date BETWEEN ? AND ?
                                  AND status = 'completed'
                             THEN price_snapshot ELSE 0 END)
                        AS actual_revenue
                FROM appointments
                """,
                (
                    today_iso,
                    start_7,
                    today_iso,
                    start_30,
                    today_iso,
                    start_30,
                    today_iso,
                    start_30,
                    today_iso,
                    start_30,
                    today_iso,
                    today_iso,
                    start_30,
                    today_iso,
                ),
            )
            summary = dict(await cursor.fetchone())
            cursor = await connection.execute(
                """
                SELECT s.name, COUNT(*) AS count
                FROM appointments AS a
                JOIN services AS s ON s.id = a.service_id
                WHERE a.status = 'completed'
                GROUP BY s.id ORDER BY count DESC LIMIT 3
                """
            )
            summary["popular_services"] = [dict(row) for row in await cursor.fetchall()]
            cursor = await connection.execute(
                """
                SELECT m.name,
                       (SELECT COUNT(*) FROM appointments AS a
                        WHERE a.master_id = m.id
                          AND a.status IN ('confirmed', 'completed'))
                           AS booking_count,
                       (SELECT ROUND(AVG(r.rating), 2) FROM reviews AS r
                        WHERE r.master_id = m.id) AS average_rating
                FROM masters AS m
                ORDER BY booking_count DESC
                """
            )
            summary["masters"] = [dict(row) for row in await cursor.fetchall()]
        return summary

    @staticmethod
    def _waitlist_select() -> str:
        return """
            SELECT w.id, w.telegram_id, w.service_id, s.name AS service_name,
                   w.master_id, m.name AS master_name, w.requested_date,
                   w.time_from, w.time_to, w.status, w.offered_start_time,
                   w.offered_end_time, w.offer_expires_at, w.created_at
            FROM waitlist_entries AS w
            JOIN services AS s ON s.id = w.service_id
            JOIN masters AS m ON m.id = w.master_id
        """


def _add_minutes(start_time: str, minutes: int) -> str:
    value = datetime.combine(date.min, time.fromisoformat(start_time))
    return (value + timedelta(minutes=minutes)).strftime("%H:%M")
