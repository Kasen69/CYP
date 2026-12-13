import json
from datetime import datetime, timedelta, timezone
import aiosqlite

from config import ADMIN_IDS, CATEGORIES, DB_NAME, DEFAULT_SETTINGS


def utc_now() -> datetime:
    """Return naive UTC datetime without triggering Python 3.12+ utcnow deprecation."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def _ensure_columns(db: aiosqlite.Connection, table: str, columns: dict[str, str]) -> None:
    """Add missing columns to an existing table without dropping data."""
    async with db.execute(f"PRAGMA table_info({table})") as cursor:
        existing = {row[1] for row in await cursor.fetchall()}
    for col_name, col_def in columns.items():
        if col_name not in existing:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


async def init_db() -> None:
    """Initialize SQLite schema, migrate missing columns, and seed default settings."""
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                role TEXT,
                nickname TEXT,
                student_name TEXT,
                categories TEXT,
                is_blocked INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS questions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                schoolkid_id INTEGER,
                category TEXT,
                text TEXT,
                status TEXT DEFAULT 'Очікує перевірки',
                moderator_comment TEXT,
                approved_at TIMESTAMP,
                last_distributed_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS answers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_id INTEGER,
                student_id INTEGER,
                text TEXT,
                status TEXT DEFAULT 'Очікує перевірки',
                moderator_comment TEXT,
                sent_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS question_assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                status TEXT DEFAULT 'sent',
                assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(question_id, student_id)
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS moderation_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                moderator_id INTEGER NOT NULL,
                target_type TEXT NOT NULL,
                target_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                comment TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS violation_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reporter_id INTEGER NOT NULL,
                target_type TEXT NOT NULL,
                target_id INTEGER NOT NULL,
                offender_id INTEGER,
                reason TEXT NOT NULL,
                status TEXT DEFAULT 'open',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS pending_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE,
                nickname TEXT NOT NULL,
                role TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        await _ensure_columns(
            db,
            "users",
            {
                "nickname": "TEXT",
            },
        )

        await _ensure_columns(
            db,
            "questions",
            {
                "approved_at": "TIMESTAMP",
                "last_distributed_at": "TIMESTAMP",
            },
        )
        await _ensure_columns(
            db,
            "answers",
            {
                "sent_at": "TIMESTAMP",
            },
        )

        # Seed default settings if absent
        for key, value in DEFAULT_SETTINGS.items():
            await db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        await db.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            ("categories", json.dumps(CATEGORIES, ensure_ascii=False)),
        )

        # Sync existing statuses casing if legacy rows exist
        await db.execute(
            "UPDATE questions SET status = 'Очікує перевірки' WHERE status = 'очікує перевірки'"
        )
        await db.execute(
            "UPDATE answers SET status = 'Очікує перевірки' WHERE status = 'очікує перевірки'"
        )

        await db.commit()


async def get_or_create_user(user_id: int, username: str | None, full_name: str | None) -> tuple[str | None, int]:
    clean_uname = username.lstrip("@").strip().lower() if username else None
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT role, is_blocked, nickname FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                role, is_blocked, existing_nick = row
                if role is None and clean_uname and user_id not in ADMIN_IDS:
                    async with db.execute(
                        "SELECT id, nickname, role FROM pending_accounts WHERE LOWER(username) = ?",
                        (clean_uname,),
                    ) as pc:
                        prow = await pc.fetchone()
                    if prow:
                        p_id, p_nick, p_role = prow
                        role = p_role
                        st_name = p_nick if p_role == "student" else None
                        await db.execute(
                            """
                            UPDATE users
                            SET username = ?, full_name = ?, role = ?,
                                nickname = COALESCE(nickname, ?),
                                student_name = COALESCE(student_name, ?)
                            WHERE user_id = ?
                            """,
                            (username, full_name, role, p_nick, st_name, user_id),
                        )
                        await db.execute("DELETE FROM pending_accounts WHERE id = ?", (p_id,))
                        await db.commit()
                        return role, is_blocked

                await db.execute(
                    "UPDATE users SET username = ?, full_name = ? WHERE user_id = ?",
                    (username, full_name, user_id),
                )
                await db.commit()
                return role, is_blocked

        role = "admin" if user_id in ADMIN_IDS else None
        nickname = None
        student_name = None
        if role is None and clean_uname:
            async with db.execute(
                "SELECT id, nickname, role FROM pending_accounts WHERE LOWER(username) = ?",
                (clean_uname,),
            ) as pc:
                prow = await pc.fetchone()
            if prow:
                p_id, p_nick, p_role = prow
                role = p_role
                nickname = p_nick
                if p_role == "student":
                    student_name = p_nick
                await db.execute("DELETE FROM pending_accounts WHERE id = ?", (p_id,))

        await db.execute(
            "INSERT INTO users (user_id, username, full_name, role, nickname, student_name) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, username, full_name, role, nickname, student_name),
        )
        await db.commit()
        return role, 0


async def get_user(user_id: int) -> dict | None:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def get_effective_role(user_id: int) -> str | None:
    """Return 'admin' for configured ADMIN_IDS regardless of DB value (НФВ-7), else DB role."""
    if user_id in ADMIN_IDS:
        return "admin"
    user = await get_user(user_id)
    return user["role"] if user else None


async def update_user_role(user_id: int, role: str | None) -> None:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE users SET role = ? WHERE user_id = ?", (role, user_id))
        await db.commit()


async def update_user_nickname(user_id: int, nickname: str) -> None:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            UPDATE users
            SET nickname = ?,
                student_name = CASE WHEN role = 'student' THEN COALESCE(student_name, ?) ELSE student_name END
            WHERE user_id = ?
            """,
            (nickname, nickname, user_id),
        )
        await db.commit()


async def find_user_by_identifier(identifier: str) -> dict | None:
    """Find user by numeric Telegram ID or @username / nickname."""
    raw = identifier.strip()
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        if raw.isdigit():
            async with db.execute("SELECT * FROM users WHERE user_id = ?", (int(raw),)) as c:
                row = await c.fetchone()
                if row:
                    return dict(row)
        clean = raw.lstrip("@").strip().lower()
        async with db.execute(
            "SELECT * FROM users WHERE LOWER(username) = ? OR LOWER(nickname) = ? LIMIT 1",
            (clean, clean),
        ) as c:
            row = await c.fetchone()
            return dict(row) if row else None


async def upsert_pending_account(username: str, nickname: str, role: str) -> None:
    clean = username.lstrip("@").strip().lower()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT INTO pending_accounts (username, nickname, role, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(username) DO UPDATE SET
                nickname = excluded.nickname,
                role = excluded.role
            """,
            (clean, nickname, role, utc_now().isoformat()),
        )
        await db.commit()


async def get_pending_accounts() -> list[dict]:
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM pending_accounts ORDER BY id DESC") as c:
            return [dict(r) for r in await c.fetchall()]


async def delete_pending_account(pending_id: int) -> None:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("DELETE FROM pending_accounts WHERE id = ?", (pending_id,))
        await db.commit()


async def update_student_profile(user_id: int, student_name: str, categories: list[str]) -> None:
    cats_str = ",".join(categories)
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "UPDATE users SET role = 'student', nickname = COALESCE(nickname, ?), student_name = ?, categories = ? WHERE user_id = ?",
            (student_name, student_name, cats_str, user_id),
        )
        await db.commit()


async def update_student_categories(user_id: int, categories: list[str]) -> None:
    cats_str = ",".join(categories)
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "UPDATE users SET categories = ? WHERE user_id = ?",
            (cats_str, user_id),
        )
        await db.commit()


async def set_user_blocked(user_id: int, blocked: bool) -> None:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "UPDATE users SET is_blocked = ? WHERE user_id = ?",
            (1 if blocked else 0, user_id),
        )
        await db.commit()


async def delete_user_data(user_id: int) -> None:
    """Delete personal data for a user upon admin processing (НФВ-4)."""
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("DELETE FROM question_assignments WHERE student_id = ?", (user_id,))
        await db.execute("DELETE FROM answers WHERE student_id = ?", (user_id,))
        await db.execute("DELETE FROM questions WHERE schoolkid_id = ?", (user_id,))
        await db.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        await db.commit()


async def get_setting(key: str, default: str | None = None) -> str | None:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else default


async def set_setting(key: str, value: str) -> None:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await db.commit()


async def get_categories() -> list[str]:
    raw = await get_setting("categories")
    if not raw:
        return list(CATEGORIES)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list) and parsed:
            return [str(x) for x in parsed]
    except json.JSONDecodeError:
        pass
    return list(CATEGORIES)


async def set_categories(categories: list[str]) -> None:
    await set_setting("categories", json.dumps(categories, ensure_ascii=False))


async def get_int_setting(key: str, default: int) -> int:
    val = await get_setting(key)
    if val is None:
        return default
    try:
        return int(val)
    except ValueError:
        return default


async def get_moderator_and_admin_ids() -> list[int]:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT user_id FROM users WHERE role IN ('moderator', 'admin') AND is_blocked = 0"
        ) as cursor:
            rows = await cursor.fetchall()
            ids = {row[0] for row in rows}
    ids.update(ADMIN_IDS)
    return list(ids)


async def get_moderator_ids() -> list[int]:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT user_id FROM users WHERE role = 'moderator' AND is_blocked = 0"
        ) as cursor:
            rows = await cursor.fetchall()
            return [row[0] for row in rows]


async def log_moderation_action(
    moderator_id: int,
    target_type: str,
    target_id: int,
    action: str,
    comment: str | None = None,
) -> None:
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT INTO moderation_logs (moderator_id, target_type, target_id, action, comment, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (moderator_id, target_type, target_id, action, comment, utc_now().isoformat()),
        )
        await db.commit()


async def create_violation_report(
    reporter_id: int,
    target_type: str,
    target_id: int,
    offender_id: int | None,
    reason: str,
) -> int:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            """
            INSERT INTO violation_reports (reporter_id, target_type, target_id, offender_id, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (reporter_id, target_type, target_id, offender_id, reason, utc_now().isoformat()),
        ) as cursor:
            report_id = cursor.lastrowid
        await db.commit()
        return report_id


async def check_question_spam(schoolkid_id: int, text: str) -> str | None:
    """
    Check duplicate question and spam limits (НФВ-5).
    Returns error message key ('duplicate' | 'spam') or None if allowed.
    """
    normalized = " ".join(text.lower().split())
    cooldown = await get_int_setting("question_cooldown_seconds", 60)
    max_per_day = await get_int_setting("max_questions_per_day", 5)

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT text, created_at FROM questions WHERE schoolkid_id = ? ORDER BY id DESC",
            (schoolkid_id,),
        ) as cursor:
            rows = await cursor.fetchall()

    now = utc_now()
    day_ago = now - timedelta(days=1)
    recent_24h = 0

    for existing_text, created_raw in rows:
        if " ".join(existing_text.lower().split()) == normalized:
            return "duplicate"
        try:
            created_dt = datetime.fromisoformat(created_raw)
        except (TypeError, ValueError):
            continue
        if (now - created_dt).total_seconds() < cooldown:
            return "spam"
        if created_dt >= day_ago:
            recent_24h += 1

    if max_per_day > 0 and recent_24h >= max_per_day:
        return "spam"
    return None
