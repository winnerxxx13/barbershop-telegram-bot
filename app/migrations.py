from __future__ import annotations

from collections.abc import Awaitable, Callable

import aiosqlite

LATEST_SCHEMA_VERSION = 3


BASELINE_SCHEMA = """
CREATE TABLE IF NOT EXISTS services (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    price INTEGER NOT NULL CHECK(price >= 0),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS masters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1))
);

CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL,
    service_id INTEGER NOT NULL REFERENCES services(id),
    master_id INTEGER NOT NULL REFERENCES masters(id),
    appointment_date TEXT NOT NULL,
    appointment_time TEXT NOT NULL,
    client_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK(status IN ('confirmed', 'cancelled')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    cancelled_at TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_confirmed_master_slot
ON appointments(master_id, appointment_date, appointment_time)
WHERE status = 'confirmed';

CREATE INDEX IF NOT EXISTS idx_appointments_client
ON appointments(telegram_id, status, appointment_date, appointment_time);

CREATE INDEX IF NOT EXISTS idx_appointments_schedule
ON appointments(status, appointment_date, appointment_time);
"""


async def get_schema_version(connection: aiosqlite.Connection) -> int:
    cursor = await connection.execute("PRAGMA user_version")
    row = await cursor.fetchone()
    return int(row[0])


async def run_migrations(connection: aiosqlite.Connection) -> None:
    version = await get_schema_version(connection)
    if version > LATEST_SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {version} is newer than supported "
            f"version {LATEST_SCHEMA_VERSION}."
        )

    if version == 0:
        cursor = await connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'appointments'"
        )
        existing_schema = await cursor.fetchone() is not None
        if not existing_schema:
            await connection.executescript(BASELINE_SCHEMA)
        await connection.execute("PRAGMA user_version = 1")
        await connection.commit()
        version = 1

    migrations: dict[int, Callable[[aiosqlite.Connection], Awaitable[None]]] = {
        2: _migrate_to_v2,
        3: _migrate_to_v3,
    }
    while version < LATEST_SCHEMA_VERSION:
        target = version + 1
        migration = migrations[target]
        try:
            await connection.execute("BEGIN IMMEDIATE")
            await migration(connection)
            await connection.execute(f"PRAGMA user_version = {target}")
            await connection.commit()
        except Exception:
            await connection.rollback()
            raise
        version = target


async def _migrate_to_v2(connection: aiosqlite.Connection) -> None:
    await connection.execute(
        """
        ALTER TABLE services
        ADD COLUMN duration_minutes INTEGER NOT NULL DEFAULT 60
        CHECK(duration_minutes > 0 AND duration_minutes % 30 = 0)
        """
    )
    await connection.execute(
        """
        UPDATE services
        SET duration_minutes = CASE name
            WHEN 'Мужская стрижка' THEN 60
            WHEN 'Стрижка + борода' THEN 90
            WHEN 'Оформление бороды' THEN 30
            ELSE 60
        END
        """
    )

    await _execute_statements(
        connection,
        """
        CREATE TABLE clients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL UNIQUE,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        INSERT INTO clients(telegram_id, name, phone, first_seen_at, last_seen_at)
        SELECT
            telegram_id,
            MAX(client_name),
            MAX(phone),
            MIN(created_at),
            MAX(created_at)
        FROM appointments
        GROUP BY telegram_id;

        CREATE TABLE appointments_v2 (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER NOT NULL REFERENCES clients(id),
            telegram_id INTEGER NOT NULL,
            service_id INTEGER NOT NULL REFERENCES services(id),
            master_id INTEGER NOT NULL REFERENCES masters(id),
            appointment_date TEXT NOT NULL,
            appointment_time TEXT NOT NULL,
            appointment_end_time TEXT NOT NULL,
            price_snapshot INTEGER NOT NULL CHECK(price_snapshot >= 0),
            client_name TEXT NOT NULL,
            phone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'confirmed'
                CHECK(status IN ('confirmed', 'completed', 'cancelled', 'no_show')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            cancelled_at TEXT,
            attendance_confirmed_at TEXT,
            reminder_sent_at TEXT,
            review_requested_at TEXT,
            rescheduled_at TEXT
        );

        INSERT INTO appointments_v2(
            id, client_id, telegram_id, service_id, master_id,
            appointment_date, appointment_time, appointment_end_time,
            price_snapshot, client_name, phone, status, created_at, cancelled_at
        )
        SELECT
            a.id,
            c.id,
            a.telegram_id,
            a.service_id,
            a.master_id,
            a.appointment_date,
            a.appointment_time,
            substr(
                time(a.appointment_time, '+' || s.duration_minutes || ' minutes'),
                1,
                5
            ),
            s.price,
            a.client_name,
            a.phone,
            a.status,
            a.created_at,
            a.cancelled_at
        FROM appointments AS a
        JOIN clients AS c ON c.telegram_id = a.telegram_id
        JOIN services AS s ON s.id = a.service_id;

        DROP TABLE appointments;
        ALTER TABLE appointments_v2 RENAME TO appointments;

        CREATE UNIQUE INDEX uq_confirmed_master_start
        ON appointments(master_id, appointment_date, appointment_time)
        WHERE status = 'confirmed';

        CREATE INDEX idx_appointments_client
        ON appointments(client_id, status, appointment_date, appointment_time);

        CREATE INDEX idx_appointments_telegram
        ON appointments(telegram_id, status, appointment_date, appointment_time);

        CREATE INDEX idx_appointments_schedule
        ON appointments(master_id, status, appointment_date, appointment_time);

        CREATE TABLE master_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
            weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            UNIQUE(master_id, weekday),
            CHECK(start_time < end_time)
        );

        CREATE TABLE master_breaks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
            weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            CHECK(start_time < end_time)
        );

        CREATE INDEX idx_master_breaks_day
        ON master_breaks(master_id, weekday);

        CREATE TABLE master_time_off (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            master_id INTEGER NOT NULL REFERENCES masters(id) ON DELETE CASCADE,
            date TEXT NOT NULL,
            start_time TEXT NOT NULL DEFAULT '00:00',
            end_time TEXT NOT NULL DEFAULT '23:59',
            reason TEXT,
            CHECK(start_time < end_time)
        );

        CREATE INDEX idx_master_time_off_date
        ON master_time_off(master_id, date);
        """,
    )


async def _execute_statements(connection: aiosqlite.Connection, script: str) -> None:
    for statement in script.split(";"):
        if statement.strip():
            await connection.execute(statement)


async def _migrate_to_v3(connection: aiosqlite.Connection) -> None:
    await _execute_statements(
        connection,
        """
        CREATE TABLE waitlist_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_id INTEGER REFERENCES clients(id),
            telegram_id INTEGER NOT NULL,
            service_id INTEGER NOT NULL REFERENCES services(id),
            master_id INTEGER NOT NULL REFERENCES masters(id),
            requested_date TEXT NOT NULL,
            time_from TEXT NOT NULL,
            time_to TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active', 'offered', 'booked', 'cancelled', 'expired')),
            offered_start_time TEXT,
            offered_end_time TEXT,
            offer_expires_at TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK(time_from < time_to)
        );

        CREATE INDEX idx_waitlist_matching
        ON waitlist_entries(master_id, requested_date, status, created_at);

        CREATE UNIQUE INDEX uq_active_waitlist_request
        ON waitlist_entries(telegram_id, service_id, master_id, requested_date,
                            time_from, time_to)
        WHERE status IN ('active', 'offered');

        CREATE TABLE reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            appointment_id INTEGER NOT NULL UNIQUE
                REFERENCES appointments(id) ON DELETE CASCADE,
            telegram_id INTEGER NOT NULL,
            master_id INTEGER NOT NULL REFERENCES masters(id),
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            comment TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX idx_reviews_master ON reviews(master_id, created_at);
        """,
    )
