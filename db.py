import sqlite3
import sys
from pathlib import Path


def get_db_path() -> Path:
    if getattr(sys, "frozen", False):
        base_dir = Path(sys.executable).resolve().parent
    else:
        base_dir = Path(__file__).resolve().parent
    return base_dir / "coop_gigs.db"


DB_PATH = get_db_path()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('worker', 'resident')),
                ward_or_area TEXT NOT NULL,
                coop_shares INTEGER NOT NULL DEFAULT 1 CHECK (coop_shares >= 1),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                base_rate REAL NOT NULL CHECK (base_rate > 0),
                coop_fee_pct REAL NOT NULL DEFAULT 10.0 CHECK (coop_fee_pct >= 0 AND coop_fee_pct <= 50),
                FOREIGN KEY (provider_id) REFERENCES members(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service_id INTEGER NOT NULL,
                client_name TEXT NOT NULL,
                scheduled_date TEXT NOT NULL,
                time_slot TEXT NOT NULL DEFAULT '09:00 AM - 11:00 AM',
                status TEXT NOT NULL DEFAULT 'requested'
                    CHECK (status IN ('requested', 'confirmed', 'completed', 'cancelled')),
                gross_amount REAL NOT NULL,
                coop_pool_amount REAL NOT NULL,
                worker_payout REAL NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (service_id) REFERENCES services(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER NOT NULL UNIQUE,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                comment TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE
            );
            """
        )

        # Safe migration for pre-existing coop_gigs.db files
        booking_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(bookings)").fetchall()
        }
        if "time_slot" not in booking_cols:
            conn.execute(
                "ALTER TABLE bookings ADD COLUMN time_slot TEXT NOT NULL DEFAULT '09:00 AM - 11:00 AM'"
            )

        member_count = conn.execute("SELECT COUNT(*) AS cnt FROM members").fetchone()["cnt"]
        if member_count == 0:
            conn.executemany(
                "INSERT INTO members (name, role, ward_or_area, coop_shares) VALUES (?, ?, ?, ?)",
                [
                    ("Asha Rao", "worker", "Ward 4 - Plumbing & Electrical", 5),
                    ("Ramesh Gowda", "worker", "Ward 7 - Garden & Community Care", 3),
                    ("Meera Nair", "resident", "Ward 4", 1),
                ],
            )

        service_count = conn.execute("SELECT COUNT(*) AS cnt FROM services").fetchone()["cnt"]
        if service_count == 0:
            asha_id = conn.execute(
                "SELECT id FROM members WHERE name = 'Asha Rao'"
            ).fetchone()["id"]
            ramesh_id = conn.execute(
                "SELECT id FROM members WHERE name = 'Ramesh Gowda'"
            ).fetchone()["id"]
            conn.executemany(
                """
                INSERT INTO services (provider_id, title, category, base_rate, coop_fee_pct)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (asha_id, "Leaky Tap & Pipe Fix", "Plumbing", 350.0, 10.0),
                    (ramesh_id, "Yard Trimming & Composting", "Community & Yard", 500.0, 10.0),
                ],
            )