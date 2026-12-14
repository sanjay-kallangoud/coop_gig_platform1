import sqlite3
import sys
from pathlib import Path


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


DB_PATH = get_base_dir() / "coop_gigs.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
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
                coop_shares INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                base_rate REAL NOT NULL CHECK (base_rate > 0),
                coop_fee_pct REAL NOT NULL DEFAULT 10.0,
                available INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY (provider_id) REFERENCES members (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service_id INTEGER NOT NULL,
                client_name TEXT NOT NULL,
                scheduled_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'requested'
                    CHECK (status IN ('requested', 'confirmed', 'completed', 'cancelled')),
                gross_amount REAL NOT NULL,
                coop_pool_amount REAL NOT NULL,
                worker_payout REAL NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (service_id) REFERENCES services (id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER NOT NULL UNIQUE,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                comment TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings (id) ON DELETE CASCADE
            );
            """
        )

        # Seed sample cooperative data only if members table is empty
        count = conn.execute("SELECT COUNT(*) AS cnt FROM members").fetchone()["cnt"]
        if count == 0:
            conn.executemany(
                "INSERT INTO members (name, role, ward_or_area, coop_shares) VALUES (?, ?, ?, ?)",
                [
                    ("Asha Rao", "worker", "Ward 4 - Plumbing & Electrical", 5),
                    ("Ramesh Gowda", "worker", "Ward 7 - Garden & Community Care", 3),
                    ("Meera Nair", "resident", "Ward 4", 1),
                ],
            )
            asha_id = conn.execute(
                "SELECT id FROM members WHERE name = ?", ("Asha Rao",)
            ).fetchone()["id"]
            ramesh_id = conn.execute(
                "SELECT id FROM members WHERE name = ?", ("Ramesh Gowda",)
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