from __future__ import annotations

import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import aiosqlite

from app.migrations import LATEST_SCHEMA_VERSION, get_schema_version, run_migrations
from app.models import (
    Appointment,
    ClientSummary,
    DayAvailability,
    Master,
    Service,
    TimeInterval,
)
from app.repositories.engagement import EngagementRepositoryMixin
from app.services.appointments import appointment_starts_at, modification_allowed
from app.services.booking import available_time_slots


class SlotAlreadyBookedError(Exception):
    """Raised when the selected interval is no longer available."""


class InvalidBookingSlotError(Exception):
    """Raised when a slot is outside the master's working schedule."""


class LateModificationError(Exception):
    """Raised when a client tries to change a booking after the deadline."""


class InvalidStatusTransitionError(Exception):
    """Raised when an appointment status transition is not allowed."""


class Database(EngagementRepositoryMixin):
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.last_backup_path: Path | None = None

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if await self._existing_database_needs_migration():
            self.last_backup_path = self._create_backup()

        async with self._connect() as connection:
            await run_migrations(connection)
            await self._seed_demo_data(connection)
            await connection.commit()

    async def _existing_database_needs_migration(self) -> bool:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return False
        connection = await aiosqlite.connect(self.path)
        try:
            version = await get_schema_version(connection)
            return version < LATEST_SCHEMA_VERSION
        finally:
            await connection.close()

    def _create_backup(self) -> Path:
        backup_directory = self.path.parent / "backups"
        backup_directory.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        backup_path = backup_directory / f"{self.path.stem}-{timestamp}.db"
        shutil.copy2(self.path, backup_path)
        return backup_path

    @asynccontextmanager
    async def _connect(self) -> AsyncIterator[aiosqlite.Connection]:
        connection = await aiosqlite.connect(self.path)
        try:
            await connection.execute("PRAGMA foreign_keys = ON")
            await connection.execute("PRAGMA journal_mode = WAL")
            await connection.execute("PRAGMA busy_timeout = 5000")
            yield connection
        finally:
            await connection.close()

    async def _seed_demo_data(self, connection: aiosqlite.Connection) -> None:
        await connection.executemany(
            """
            INSERT OR IGNORE INTO services(name, price, duration_minutes)
            VALUES (?, ?, ?)
            """,
            [
                ("Мужская стрижка", 1500, 60),
                ("Стрижка + борода", 2200, 90),
                ("Оформление бороды", 1000, 30),
            ],
        )
        await connection.executemany(
            "INSERT OR IGNORE INTO masters(name) VALUES (?)",
            [("Алексей",), ("Михаил",), ("Даниил",)],
        )

        cursor = await connection.execute(
            "SELECT id, name FROM masters WHERE is_active = 1 ORDER BY id"
        )
        masters = await cursor.fetchall()
        schedule_templates = {
            "Алексей": (range(5), "10:00", "20:00", "14:00", "14:30"),
            "Михаил": (range(1, 6), "11:00", "20:00", "15:00", "15:30"),
            "Даниил": (range(2, 7), "10:00", "19:00", "13:30", "14:00"),
        }
        for master_id, master_name in masters:
            cursor = await connection.execute(
                "SELECT COUNT(*) FROM master_schedules WHERE master_id = ?",
                (master_id,),
            )
            schedule_count = (await cursor.fetchone())[0]
            if schedule_count:
                continue

            weekdays, start, end, break_start, break_end = schedule_templates.get(
                master_name,
                (range(5), "10:00", "20:00", "14:00", "14:30"),
            )
            for weekday in weekdays:
                await connection.execute(
                    """
                    INSERT OR IGNORE INTO master_schedules(
                        master_id, weekday, start_time, end_time
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (master_id, weekday, start, end),
                )
                await connection.execute(
                    """
                    INSERT INTO master_breaks(master_id, weekday, start_time, end_time)
                    SELECT ?, ?, ?, ?
                    WHERE NOT EXISTS (
                        SELECT 1 FROM master_breaks
                        WHERE master_id = ? AND weekday = ?
                          AND start_time = ? AND end_time = ?
                    )
                    """,
                    (
                        master_id,
                        weekday,
                        break_start,
                        break_end,
                        master_id,
                        weekday,
                        break_start,
                        break_end,
                    ),
                )

    async def get_services(self) -> list[Service]:
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                """
                SELECT id, name, price, duration_minutes
                FROM services WHERE is_active = 1 ORDER BY id
                """
            )
            rows = await cursor.fetchall()
        return [Service(**dict(row)) for row in rows]

    async def get_service(self, service_id: int) -> Service | None:
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                """
                SELECT id, name, price, duration_minutes
                FROM services WHERE id = ? AND is_active = 1
                """,
                (service_id,),
            )
            row = await cursor.fetchone()
        return Service(**dict(row)) if row else None

    async def get_masters(self) -> list[Master]:
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                "SELECT id, name FROM masters WHERE is_active = 1 ORDER BY id"
            )
            rows = await cursor.fetchall()
        return [Master(**dict(row)) for row in rows]

    async def get_master(self, master_id: int) -> Master | None:
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                "SELECT id, name FROM masters WHERE id = ? AND is_active = 1",
                (master_id,),
            )
            row = await cursor.fetchone()
        return Master(**dict(row)) if row else None

    async def get_day_availability(
        self,
        master_id: int,
        appointment_date: date,
        *,
        exclude_appointment_id: int | None = None,
    ) -> DayAvailability:
        async with self._connect() as connection:
            return await self._get_day_availability(
                connection,
                master_id,
                appointment_date,
                exclude_appointment_id=exclude_appointment_id,
            )

    async def _get_day_availability(
        self,
        connection: aiosqlite.Connection,
        master_id: int,
        appointment_date: date,
        *,
        exclude_appointment_id: int | None = None,
    ) -> DayAvailability:
        cursor = await connection.execute(
            """
            SELECT start_time, end_time
            FROM master_schedules
            WHERE master_id = ? AND weekday = ?
            """,
            (master_id, appointment_date.weekday()),
        )
        schedule_row = await cursor.fetchone()
        work_period = TimeInterval(*schedule_row) if schedule_row else None

        cursor = await connection.execute(
            """
            SELECT start_time, end_time FROM master_breaks
            WHERE master_id = ? AND weekday = ? ORDER BY start_time
            """,
            (master_id, appointment_date.weekday()),
        )
        breaks = tuple(TimeInterval(*row) for row in await cursor.fetchall())

        cursor = await connection.execute(
            """
            SELECT start_time, end_time FROM master_time_off
            WHERE master_id = ? AND date = ? ORDER BY start_time
            """,
            (master_id, appointment_date.isoformat()),
        )
        time_off = tuple(TimeInterval(*row) for row in await cursor.fetchall())

        exclusion = "" if exclude_appointment_id is None else "AND id != ?"
        parameters: tuple[object, ...] = (
            master_id,
            appointment_date.isoformat(),
        )
        if exclude_appointment_id is not None:
            parameters += (exclude_appointment_id,)
        cursor = await connection.execute(
            f"""
            SELECT appointment_time, appointment_end_time
            FROM appointments
            WHERE master_id = ? AND appointment_date = ?
              AND status = 'confirmed' {exclusion}
            ORDER BY appointment_time
            """,
            parameters,
        )
        appointments = tuple(TimeInterval(*row) for row in await cursor.fetchall())
        return DayAvailability(work_period, breaks, time_off, appointments)

    async def get_available_slots(
        self,
        master_id: int,
        service_id: int,
        appointment_date: date,
        now: datetime,
        *,
        exclude_appointment_id: int | None = None,
    ) -> list[str]:
        service = await self.get_service(service_id)
        if service is None:
            return []
        availability = await self.get_day_availability(
            master_id,
            appointment_date,
            exclude_appointment_id=exclude_appointment_id,
        )
        return available_time_slots(
            appointment_date, availability, service.duration_minutes, now
        )

    async def get_available_dates(
        self,
        master_id: int,
        service_id: int,
        start_date: date,
        now: datetime,
        days: int = 14,
        *,
        exclude_appointment_id: int | None = None,
    ) -> list[date]:
        result: list[date] = []
        for offset in range(days):
            candidate = start_date + timedelta(days=offset)
            if await self.get_available_slots(
                master_id,
                service_id,
                candidate,
                now,
                exclude_appointment_id=exclude_appointment_id,
            ):
                result.append(candidate)
        return result

    async def get_working_dates(
        self,
        master_id: int,
        service_id: int,
        start_date: date,
        now: datetime,
        days: int = 14,
    ) -> list[date]:
        service = await self.get_service(service_id)
        if service is None:
            return []
        result: list[date] = []
        for offset in range(days):
            candidate = start_date + timedelta(days=offset)
            availability = await self.get_day_availability(master_id, candidate)
            structural = DayAvailability(
                availability.work_period,
                availability.breaks,
                availability.time_off,
                (),
            )
            if available_time_slots(
                candidate, structural, service.duration_minutes, now
            ):
                result.append(candidate)
        return result

    async def get_booked_times(self, master_id: int, appointment_date: str) -> set[str]:
        availability = await self.get_day_availability(
            master_id, date.fromisoformat(appointment_date)
        )
        return {item.start_time for item in availability.appointments}

    async def create_appointment(
        self,
        *,
        telegram_id: int,
        service_id: int,
        master_id: int,
        appointment_date: str,
        appointment_time: str,
        client_name: str,
        phone: str,
    ) -> Appointment:
        selected_date = date.fromisoformat(appointment_date)
        async with self._connect() as connection:
            try:
                await connection.execute("BEGIN IMMEDIATE")
                service = await self._get_service_for_update(connection, service_id)
                if service is None:
                    raise InvalidBookingSlotError("Service is inactive or missing.")
                end_time = _add_minutes(appointment_time, service.duration_minutes)
                availability = await self._get_day_availability(
                    connection, master_id, selected_date
                )
                structural_now = datetime.combine(
                    selected_date - timedelta(days=1), time.min, tzinfo=UTC
                )
                if appointment_time not in available_time_slots(
                    selected_date,
                    availability,
                    service.duration_minutes,
                    structural_now,
                ):
                    if any(
                        item.start_time < end_time and item.end_time > appointment_time
                        for item in availability.appointments
                    ):
                        raise SlotAlreadyBookedError
                    raise InvalidBookingSlotError

                await connection.execute(
                    """
                    INSERT INTO clients(telegram_id, name, phone)
                    VALUES (?, ?, ?)
                    ON CONFLICT(telegram_id) DO UPDATE SET
                        name = excluded.name,
                        phone = excluded.phone,
                        last_seen_at = CURRENT_TIMESTAMP
                    """,
                    (telegram_id, client_name, phone),
                )
                cursor = await connection.execute(
                    "SELECT id FROM clients WHERE telegram_id = ?", (telegram_id,)
                )
                client_id = int((await cursor.fetchone())[0])
                cursor = await connection.execute(
                    """
                    INSERT INTO appointments(
                        client_id, telegram_id, service_id, master_id,
                        appointment_date, appointment_time, appointment_end_time,
                        price_snapshot, client_name, phone
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        client_id,
                        telegram_id,
                        service_id,
                        master_id,
                        appointment_date,
                        appointment_time,
                        end_time,
                        service.price,
                        client_name,
                        phone,
                    ),
                )
                appointment_id = int(cursor.lastrowid)
                await connection.commit()
            except aiosqlite.IntegrityError as error:
                await connection.rollback()
                if "UNIQUE constraint failed" in str(error):
                    raise SlotAlreadyBookedError from error
                raise
            except Exception:
                await connection.rollback()
                raise

        appointment = await self.get_appointment(appointment_id)
        if appointment is None:
            raise RuntimeError("Created appointment could not be loaded.")
        return appointment

    async def _get_service_for_update(
        self, connection: aiosqlite.Connection, service_id: int
    ) -> Service | None:
        connection.row_factory = aiosqlite.Row
        cursor = await connection.execute(
            """
            SELECT id, name, price, duration_minutes
            FROM services WHERE id = ? AND is_active = 1
            """,
            (service_id,),
        )
        row = await cursor.fetchone()
        return Service(**dict(row)) if row else None

    async def get_appointment(self, appointment_id: int) -> Appointment | None:
        query = self._appointment_select() + " WHERE a.id = ?"
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, (appointment_id,))
            row = await cursor.fetchone()
        return Appointment(**dict(row)) if row else None

    async def get_client_appointments(
        self, telegram_id: int, today: str, current_time: str = "00:00"
    ) -> list[Appointment]:
        query = (
            self._appointment_select()
            + """
            WHERE a.telegram_id = ? AND a.status = 'confirmed'
              AND (a.appointment_date > ? OR
                  (a.appointment_date = ? AND a.appointment_time > ?))
            ORDER BY a.appointment_date, a.appointment_time
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                query, (telegram_id, today, today, current_time)
            )
            rows = await cursor.fetchall()
        return [Appointment(**dict(row)) for row in rows]

    async def get_upcoming_appointments(
        self, today: str, current_time: str = "00:00", limit: int = 50
    ) -> list[Appointment]:
        query = (
            self._appointment_select()
            + """
            WHERE a.status = 'confirmed'
              AND (a.appointment_date > ? OR
                  (a.appointment_date = ? AND a.appointment_time > ?))
            ORDER BY a.appointment_date, a.appointment_time LIMIT ?
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                query, (today, today, current_time, limit)
            )
            rows = await cursor.fetchall()
        return [Appointment(**dict(row)) for row in rows]

    async def get_appointments_by_date(
        self, appointment_date: str
    ) -> list[Appointment]:
        query = (
            self._appointment_select()
            + """
            WHERE a.appointment_date = ? AND a.status = 'confirmed'
            ORDER BY a.appointment_time
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, (appointment_date,))
            rows = await cursor.fetchall()
        return [Appointment(**dict(row)) for row in rows]

    async def cancel_appointment(
        self,
        appointment_id: int,
        telegram_id: int | None,
        *,
        now: datetime | None = None,
        deadline_hours: int = 0,
        admin_override: bool = False,
    ) -> Appointment | None:
        async with self._connect() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            cursor = await connection.execute(
                """
                SELECT telegram_id, appointment_date, appointment_time, status
                FROM appointments WHERE id = ?
                """,
                (appointment_id,),
            )
            row = await cursor.fetchone()
            if (
                row is None
                or row[3] != "confirmed"
                or (not admin_override and row[0] != telegram_id)
            ):
                await connection.rollback()
                return None
            if (
                not admin_override
                and now is not None
                and not modification_allowed(
                    await self._get_appointment_from_connection(
                        connection, appointment_id
                    ),
                    now,
                    deadline_hours,
                )
            ):
                await connection.rollback()
                raise LateModificationError
            cursor = await connection.execute(
                """
                UPDATE appointments
                SET status = 'cancelled', cancelled_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'confirmed'
                """,
                (appointment_id,),
            )
            changed = cursor.rowcount
            await connection.commit()
        return await self.get_appointment(appointment_id) if changed else None

    async def reschedule_appointment(
        self,
        appointment_id: int,
        telegram_id: int | None,
        appointment_date: str,
        appointment_time: str,
        *,
        now: datetime,
        deadline_hours: int = 0,
        admin_override: bool = False,
    ) -> Appointment | None:
        selected_date = date.fromisoformat(appointment_date)
        async with self._connect() as connection:
            try:
                await connection.execute("BEGIN IMMEDIATE")
                cursor = await connection.execute(
                    """
                    SELECT telegram_id, service_id, master_id, appointment_date,
                           appointment_time, status
                    FROM appointments WHERE id = ?
                    """,
                    (appointment_id,),
                )
                row = await cursor.fetchone()
                if (
                    row is None
                    or row[5] != "confirmed"
                    or (not admin_override and row[0] != telegram_id)
                ):
                    await connection.rollback()
                    return None
                if not admin_override and not modification_allowed(
                    await self._get_appointment_from_connection(
                        connection, appointment_id
                    ),
                    now,
                    deadline_hours,
                ):
                    await connection.rollback()
                    raise LateModificationError

                service = await self._get_service_for_update(connection, row[1])
                if service is None:
                    raise InvalidBookingSlotError("Service is inactive or missing.")
                end_time = _add_minutes(appointment_time, service.duration_minutes)
                availability = await self._get_day_availability(
                    connection,
                    row[2],
                    selected_date,
                    exclude_appointment_id=appointment_id,
                )
                if appointment_time not in available_time_slots(
                    selected_date,
                    availability,
                    service.duration_minutes,
                    now,
                ):
                    if any(
                        item.start_time < end_time and item.end_time > appointment_time
                        for item in availability.appointments
                    ):
                        raise SlotAlreadyBookedError
                    raise InvalidBookingSlotError

                await connection.execute(
                    """
                    UPDATE appointments
                    SET appointment_date = ?, appointment_time = ?,
                        appointment_end_time = ?, rescheduled_at = CURRENT_TIMESTAMP,
                        reminder_sent_at = NULL, attendance_confirmed_at = NULL
                    WHERE id = ? AND status = 'confirmed'
                    """,
                    (appointment_date, appointment_time, end_time, appointment_id),
                )
                await connection.commit()
            except aiosqlite.IntegrityError as error:
                await connection.rollback()
                if "UNIQUE constraint failed" in str(error):
                    raise SlotAlreadyBookedError from error
                raise
            except Exception:
                await connection.rollback()
                raise
        return await self.get_appointment(appointment_id)

    async def transition_appointment_status(
        self, appointment_id: int, new_status: str
    ) -> Appointment | None:
        allowed = {"cancelled", "completed", "no_show"}
        if new_status not in allowed:
            raise InvalidStatusTransitionError(new_status)
        async with self._connect() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            cursor = await connection.execute(
                "SELECT status FROM appointments WHERE id = ?", (appointment_id,)
            )
            row = await cursor.fetchone()
            if row is None:
                await connection.rollback()
                return None
            if row[0] != "confirmed":
                await connection.rollback()
                raise InvalidStatusTransitionError(f"{row[0]} -> {new_status}")
            await connection.execute(
                """
                UPDATE appointments
                SET status = ?,
                    cancelled_at = CASE
                        WHEN ? = 'cancelled' THEN CURRENT_TIMESTAMP
                        ELSE cancelled_at
                    END
                WHERE id = ? AND status = 'confirmed'
                """,
                (new_status, new_status, appointment_id),
            )
            await connection.commit()
        return await self.get_appointment(appointment_id)

    async def _get_appointment_from_connection(
        self, connection: aiosqlite.Connection, appointment_id: int
    ) -> Appointment:
        connection.row_factory = aiosqlite.Row
        cursor = await connection.execute(
            self._appointment_select() + " WHERE a.id = ?", (appointment_id,)
        )
        row = await cursor.fetchone()
        if row is None:
            raise RuntimeError("Appointment disappeared during transaction.")
        return Appointment(**dict(row))

    async def confirm_attendance(
        self, appointment_id: int, telegram_id: int
    ) -> Appointment | None:
        async with self._connect() as connection:
            cursor = await connection.execute(
                """
                UPDATE appointments
                SET attendance_confirmed_at = CURRENT_TIMESTAMP
                WHERE id = ? AND telegram_id = ? AND status = 'confirmed'
                  AND attendance_confirmed_at IS NULL
                """,
                (appointment_id, telegram_id),
            )
            changed = cursor.rowcount
            await connection.commit()
        return await self.get_appointment(appointment_id) if changed else None

    async def get_due_reminders(
        self, now: datetime, hours_before: int
    ) -> list[Appointment]:
        target = now + timedelta(hours=hours_before)
        query = (
            self._appointment_select()
            + """
            WHERE a.status = 'confirmed' AND a.reminder_sent_at IS NULL
              AND a.appointment_date BETWEEN ? AND ?
            ORDER BY a.appointment_date, a.appointment_time
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                query, (now.date().isoformat(), target.date().isoformat())
            )
            rows = await cursor.fetchall()
        appointments = [Appointment(**dict(row)) for row in rows]
        return [
            item
            for item in appointments
            if now < appointment_starts_at(item, now) <= target
        ]

    async def mark_reminder_sent(self, appointment_id: int) -> bool:
        async with self._connect() as connection:
            cursor = await connection.execute(
                """
                UPDATE appointments SET reminder_sent_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'confirmed' AND reminder_sent_at IS NULL
                """,
                (appointment_id,),
            )
            await connection.commit()
        return cursor.rowcount == 1

    async def get_client_history(self, telegram_id: int) -> list[Appointment]:
        query = (
            self._appointment_select()
            + """
            WHERE a.telegram_id = ? AND a.status = 'completed'
            ORDER BY a.appointment_date DESC, a.appointment_time DESC
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, (telegram_id,))
            rows = await cursor.fetchall()
        return [Appointment(**dict(row)) for row in rows]

    async def get_clients(self, limit: int = 50) -> list[ClientSummary]:
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(
                """
                SELECT c.id, c.telegram_id, c.name, c.phone,
                       c.first_seen_at, c.last_seen_at,
                       SUM(CASE WHEN a.status = 'completed' THEN 1 ELSE 0 END)
                           AS completed_count,
                       SUM(CASE WHEN a.status = 'cancelled' THEN 1 ELSE 0 END)
                           AS cancelled_count,
                       SUM(CASE WHEN a.status = 'no_show' THEN 1 ELSE 0 END)
                           AS no_show_count
                FROM clients AS c
                LEFT JOIN appointments AS a ON a.client_id = c.id
                GROUP BY c.id
                ORDER BY c.last_seen_at DESC
                LIMIT ?
                """,
                (limit,),
            )
            rows = await cursor.fetchall()
        return [ClientSummary(**dict(row)) for row in rows]

    async def get_all_client_appointments(
        self, telegram_id: int, limit: int = 20
    ) -> list[Appointment]:
        query = (
            self._appointment_select()
            + """
            WHERE a.telegram_id = ?
            ORDER BY a.appointment_date DESC, a.appointment_time DESC
            LIMIT ?
            """
        )
        async with self._connect() as connection:
            connection.row_factory = aiosqlite.Row
            cursor = await connection.execute(query, (telegram_id, limit))
            rows = await cursor.fetchall()
        return [Appointment(**dict(row)) for row in rows]

    @staticmethod
    def _appointment_select() -> str:
        return """
            SELECT
                a.id, a.telegram_id, a.service_id, s.name AS service_name,
                a.price_snapshot AS price, a.master_id, m.name AS master_name,
                a.appointment_date, a.appointment_time, a.appointment_end_time,
                a.client_name, a.phone, a.status, a.created_at,
                a.attendance_confirmed_at, a.reminder_sent_at,
                a.review_requested_at, a.rescheduled_at
            FROM appointments AS a
            JOIN services AS s ON s.id = a.service_id
            JOIN masters AS m ON m.id = a.master_id
        """


def _add_minutes(start_time: str, minutes: int) -> str:
    value = datetime.combine(date.min, time.fromisoformat(start_time))
    return (value + timedelta(minutes=minutes)).strftime("%H:%M")
