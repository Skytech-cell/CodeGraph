import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "repos_count.db"
START_DATE = "2026-12-11"


def init_counter():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS repo_stats (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                total INTEGER NOT NULL,
                started_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            INSERT OR IGNORE INTO repo_stats (id, total, started_at)
            VALUES (1, 0, ?)
        """, (START_DATE,))


def increment_counter():
    init_counter()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            UPDATE repo_stats
            SET total = total + 1
            WHERE id = 1
        """)
        row = conn.execute(
            "SELECT total FROM repo_stats WHERE id = 1"
        ).fetchone()
        return row[0]


def get_counter():
    init_counter()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT total, started_at FROM repo_stats WHERE id = 1"
        ).fetchone()

    return {
        "total": row[0],
        "started_at": row[1],
    }
