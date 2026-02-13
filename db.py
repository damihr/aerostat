"""
SQLite database for Smart Health Alerts. Shared by web server and Telegram bot.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any


def hash_password(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, packed_hash: str) -> bool:
    parts = packed_hash.split("$", 1)
    if len(parts) != 2:
        return False
    expected = hash_password(password, salt_hex=parts[0]).split("$", 1)[1]
    return hmac.compare_digest(parts[1], expected)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "smart_health.db"
_lock = threading.Lock()


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection | None = None) -> None:
    close_after = conn is None
    if conn is None:
        conn = _connect()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            first_name TEXT NOT NULL,
            last_name TEXT NOT NULL,
            user_group TEXT NOT NULL DEFAULT 'general',
            sensitivity TEXT NOT NULL DEFAULT 'medium',
            telegram_chat_id TEXT,
            default_lat REAL,
            default_lon REAL,
            update_interval_minutes INTEGER NOT NULL DEFAULT 60,
            alert_only_when_threshold INTEGER NOT NULL DEFAULT 0,
            last_sent_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
        CREATE INDEX IF NOT EXISTS idx_users_telegram_chat_id ON users(telegram_chat_id);
        CREATE TABLE IF NOT EXISTS telegram_subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT UNIQUE NOT NULL,
            default_lat REAL,
            default_lon REAL,
            update_interval_minutes INTEGER NOT NULL DEFAULT 60,
            alert_only_when_threshold INTEGER NOT NULL DEFAULT 0,
            sensitivity TEXT NOT NULL DEFAULT 'medium',
            last_sent_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tg_sub_chat_id ON telegram_subscribers(chat_id);
    """)
    _migrate_users_columns(conn)
    conn.commit()
    if close_after:
        conn.close()


def _migrate_users_columns(conn: sqlite3.Connection) -> None:
    for col_def in [
        ("update_interval_minutes", "INTEGER NOT NULL DEFAULT 60"),
        ("alert_only_when_threshold", "INTEGER NOT NULL DEFAULT 0"),
        ("last_sent_at", "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col_def[0]} {col_def[1]}")
        except sqlite3.OperationalError:
            pass


def get_connection() -> sqlite3.Connection:
    return _connect()


def get_user_by_username(conn: sqlite3.Connection, username: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM users WHERE username = ?", (username.strip().lower(),)
    ).fetchone()
    if row is None:
        return None
    return dict(row)


def get_user_by_telegram_chat_id(conn: sqlite3.Connection, chat_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM users WHERE telegram_chat_id = ?", (str(chat_id),)
    ).fetchone()
    if row is None:
        return None
    return dict(row)


def create_user(
    conn: sqlite3.Connection,
    *,
    username: str,
    password_hash: str,
    first_name: str,
    last_name: str,
    user_group: str = "general",
    sensitivity: str = "medium",
) -> dict[str, Any]:
    now = __utc_now()
    conn.execute(
        """INSERT INTO users (username, password_hash, first_name, last_name, user_group, sensitivity, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (username.strip().lower(), password_hash, first_name.strip(), last_name.strip(), user_group, sensitivity, now, now),
    )
    conn.commit()
    user = get_user_by_username(conn, username)
    assert user is not None
    return user


def update_user(
    conn: sqlite3.Connection,
    username: str,
    *,
    first_name: str,
    last_name: str,
    user_group: str,
    sensitivity: str,
    password_hash: str | None = None,
    update_interval_minutes: int | None = None,
    alert_only_when_threshold: bool | None = None,
) -> dict[str, Any] | None:
    user = get_user_by_username(conn, username)
    if not user:
        return None
    now = __utc_now()
    if password_hash:
        conn.execute(
            """UPDATE users SET first_name = ?, last_name = ?, user_group = ?, sensitivity = ?, password_hash = ?, updated_at = ?
               WHERE username = ?""",
            (first_name.strip(), last_name.strip(), user_group, sensitivity, password_hash, now, username.strip().lower()),
        )
    else:
        conn.execute(
            """UPDATE users SET first_name = ?, last_name = ?, user_group = ?, sensitivity = ?, updated_at = ?
               WHERE username = ?""",
            (first_name.strip(), last_name.strip(), user_group, sensitivity, now, username.strip().lower()),
        )
    if update_interval_minutes is not None:
        conn.execute("UPDATE users SET update_interval_minutes = ?, updated_at = ? WHERE username = ?", (update_interval_minutes, now, username.strip().lower()))
    if alert_only_when_threshold is not None:
        conn.execute("UPDATE users SET alert_only_when_threshold = ?, updated_at = ? WHERE username = ?", (1 if alert_only_when_threshold else 0, now, username.strip().lower()))
    conn.commit()
    return get_user_by_username(conn, username)


def set_telegram_chat_id(conn: sqlite3.Connection, username: str, chat_id: str) -> dict[str, Any] | None:
    now = __utc_now()
    conn.execute(
        "UPDATE users SET telegram_chat_id = ?, updated_at = ? WHERE username = ?",
        (str(chat_id), now, username.strip().lower()),
    )
    conn.commit()
    return get_user_by_username(conn, username)


def set_user_location(conn: sqlite3.Connection, username: str, lat: float, lon: float) -> dict[str, Any] | None:
    now = __utc_now()
    conn.execute(
        "UPDATE users SET default_lat = ?, default_lon = ?, updated_at = ? WHERE username = ?",
        (lat, lon, now, username.strip().lower()),
    )
    conn.commit()
    return get_user_by_username(conn, username)


def get_all_telegram_subscribers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Linked users (full features) + anonymous telegram_subscribers (interval-only)."""
    out = []
    rows = conn.execute(
        """SELECT username, telegram_chat_id AS chat_id, default_lat, default_lon,
                  COALESCE(update_interval_minutes, 60) AS update_interval_minutes,
                  COALESCE(alert_only_when_threshold, 0) AS alert_only_when_threshold,
                  sensitivity, user_group, last_sent_at
           FROM users WHERE telegram_chat_id IS NOT NULL AND telegram_chat_id != '' AND default_lat IS NOT NULL AND default_lon IS NOT NULL"""
    ).fetchall()
    for r in rows:
        out.append(dict(r))
    rows2 = conn.execute(
        """SELECT chat_id, default_lat, default_lon, update_interval_minutes, alert_only_when_threshold, sensitivity, last_sent_at
           FROM telegram_subscribers WHERE default_lat IS NOT NULL AND default_lon IS NOT NULL"""
    ).fetchall()
    for r in rows2:
        d = dict(r)
        d["user_group"] = "general"
        d["username"] = None  # anonymous = interval-only, no threshold
        out.append(d)
    return out


def upsert_telegram_subscriber(
    conn: sqlite3.Connection,
    chat_id: str,
    lat: float,
    lon: float,
    *,
    update_interval_minutes: int = 60,
    alert_only_when_threshold: int = 0,
    sensitivity: str = "medium",
) -> None:
    now = __utc_now()
    conn.execute(
        """INSERT INTO telegram_subscribers (chat_id, default_lat, default_lon, update_interval_minutes, alert_only_when_threshold, sensitivity, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(chat_id) DO UPDATE SET default_lat=?, default_lon=?, update_interval_minutes=?, alert_only_when_threshold=?, sensitivity=?, last_sent_at=NULL""",
        (str(chat_id), lat, lon, update_interval_minutes, alert_only_when_threshold, sensitivity, now, lat, lon, update_interval_minutes, alert_only_when_threshold, sensitivity),
    )
    conn.commit()


def set_subscriber_interval(conn: sqlite3.Connection, chat_id: str, interval_minutes: int) -> bool:
    cid = str(chat_id)
    cur = conn.execute("UPDATE users SET update_interval_minutes = ?, updated_at = ? WHERE telegram_chat_id = ?", (interval_minutes, __utc_now(), cid))
    if cur.rowcount == 0:
        conn.execute("UPDATE telegram_subscribers SET update_interval_minutes = ? WHERE chat_id = ?", (interval_minutes, cid))
    conn.commit()
    return True


def set_subscriber_threshold(conn: sqlite3.Connection, chat_id: str, only_when_exceeded: bool) -> bool:
    """Only for linked users; anonymous have no threshold."""
    v = 1 if only_when_exceeded else 0
    conn.execute("UPDATE users SET alert_only_when_threshold = ?, updated_at = ? WHERE telegram_chat_id = ?", (v, __utc_now(), str(chat_id)))
    conn.commit()
    return True


def set_subscriber_last_sent(conn: sqlite3.Connection, chat_id: str) -> None:
    cid = str(chat_id)
    now = __utc_now()
    cur = conn.execute("UPDATE users SET last_sent_at = ? WHERE telegram_chat_id = ?", (now, cid))
    if cur.rowcount == 0:
        conn.execute("UPDATE telegram_subscribers SET last_sent_at = ? WHERE chat_id = ?", (now, cid))
    conn.commit()


def get_subscriber_by_chat_id(conn: sqlite3.Connection, chat_id: str) -> dict[str, Any] | None:
    """Linked user (from users) or anonymous (from telegram_subscribers)."""
    row = conn.execute("SELECT * FROM users WHERE telegram_chat_id = ?", (str(chat_id),)).fetchone()
    if row is not None:
        return dict(row)
    row = conn.execute("SELECT * FROM telegram_subscribers WHERE chat_id = ?", (str(chat_id),)).fetchone()
    if row is not None:
        d = dict(row)
        d["telegram_chat_id"] = d.get("chat_id")
        d["user_group"] = "general"
        d["username"] = None
        return d
    return None


def unlink_telegram(conn: sqlite3.Connection, chat_id: str) -> bool:
    cid = str(chat_id)
    cur = conn.execute("UPDATE users SET telegram_chat_id = NULL, updated_at = ? WHERE telegram_chat_id = ?", (__utc_now(), cid))
    if cur.rowcount > 0:
        conn.commit()
        return True
    conn.execute("DELETE FROM telegram_subscribers WHERE chat_id = ?", (cid,))
    conn.commit()
    return True


def __utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def row_to_profile(row: dict[str, Any]) -> dict[str, Any]:
    """Serialize user row for API (no password)."""
    out = {
        "username": row.get("username") or "",
        "firstName": row.get("first_name") or "",
        "lastName": row.get("last_name") or "",
        "userGroup": row.get("user_group") or "general",
        "sensitivity": row.get("sensitivity") or "medium",
        "telegramLinked": bool(row.get("telegram_chat_id")),
        "updateIntervalMinutes": int(row.get("update_interval_minutes") or 60),
        "alertOnlyWhenThreshold": bool(row.get("alert_only_when_threshold")),
    }
    lat, lon = row.get("default_lat"), row.get("default_lon")
    if lat is not None and lon is not None:
        out["defaultLat"] = float(lat)
        out["defaultLon"] = float(lon)
    return out
