from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import AsyncIterator

import aiosqlite

from app import config
from app.config import (
    APPROVED_ANSWER_STATUSES,
    CATEGORIES,
    DEFAULT_SETTINGS,
    OPEN_QUESTION_STATUSES,
)


def utc_now() -> datetime:
    """Return a naive UTC timestamp compatible with SQLite ISO strings."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@asynccontextmanager
async def get_connection() -> AsyncIterator[aiosqlite.Connection]:
    """Open an async SQLite connection configured with row dict access."""
    async with aiosqlite.connect(config.DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        yield db


async def _ensure_columns(db: aiosqlite.Connection, table: str, columns: dict[str, str]) -> None:
    async with db.execute(f"PRAGMA table_info({table})") as cursor:
        existing = {row[1] for row in await cursor.fetchall()}
    for col_name, col_def in columns.items():
        if col_name not in existing:
            await db.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


async def init_db() -> None:
    """Create database tables, apply non-destructive migrations, and seed defaults."""
    async with aiosqlite.connect(config.DB_NAME) as db:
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

        await _ensure_columns(db, "users", {"nickname": "TEXT"})
        await _ensure_columns(
            db,
            "questions",
            {"approved_at": "TIMESTAMP", "last_distributed_at": "TIMESTAMP"},
        )
        await _ensure_columns(db, "answers", {"sent_at": "TIMESTAMP"})

        for key, value in DEFAULT_SETTINGS.items():
            await db.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        await db.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            ("categories", json.dumps(list(CATEGORIES), ensure_ascii=False)),
        )

        await db.execute(
            "UPDATE questions SET status = 'Очікує перевірки' WHERE status = 'очікує перевірки'"
        )
        await db.execute(
            "UPDATE answers SET status = 'Очікує перевірки' WHERE status = 'очікує перевірки'"
        )
        await db.commit()


# =====================================================================
# Users, Roles & Pending Accounts
# =====================================================================

async def get_or_create_user(
    user_id: int, username: str | None, full_name: str | None
) -> tuple[str | None, int]:
    """Fetch existing user or register a new one, binding any pending pre-registration."""
    clean_uname = username.lstrip("@").strip().lower() if username else None
    async with aiosqlite.connect(config.DB_NAME) as db:
        async with db.execute(
            "SELECT role, is_blocked FROM users WHERE user_id = ?", (user_id,)
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                role, is_blocked = row
                if role is None and clean_uname and user_id not in config.ADMIN_IDS:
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

        role = "admin" if user_id in config.ADMIN_IDS else None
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
            """
            INSERT INTO users (user_id, username, full_name, role, nickname, student_name)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, username, full_name, role, nickname, student_name),
        )
        await db.commit()
        return role, 0


async def get_user(user_id: int) -> dict | None:
    async with get_connection() as db:
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None


async def get_effective_role(user_id: int) -> str | None:
    """Return 'admin' for configured ADMIN_IDS regardless of DB state, else DB role."""
    if user_id in config.ADMIN_IDS:
        return "admin"
    user = await get_user(user_id)
    return user["role"] if user else None


async def update_user_role(user_id: int, role: str | None) -> None:
    async with get_connection() as db:
        await db.execute("UPDATE users SET role = ? WHERE user_id = ?", (role, user_id))
        await db.commit()


async def update_user_nickname(user_id: int, nickname: str) -> None:
    async with get_connection() as db:
        await db.execute(
            """
            UPDATE users
            SET nickname = ?,
                student_name = CASE
                    WHEN role = 'student' THEN COALESCE(student_name, ?)
                    ELSE student_name
                END
            WHERE user_id = ?
            """,
            (nickname, nickname, user_id),
        )
        await db.commit()


async def find_user_by_identifier(identifier: str) -> dict | None:
    raw = identifier.strip()
    async with get_connection() as db:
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


async def list_users_paginated(limit: int, offset: int) -> tuple[list[dict], int]:
    async with get_connection() as db:
        async with db.execute("SELECT COUNT(*) FROM users") as c:
            total = (await c.fetchone())[0]
        async with db.execute(
            """
            SELECT user_id, username, full_name, role, nickname, student_name, is_blocked
            FROM users
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ) as c:
            rows = [dict(r) for r in await c.fetchall()]
    return rows, total


async def list_moderators() -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            "SELECT user_id, username, full_name, nickname FROM users WHERE role = 'moderator'"
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def get_moderator_ids() -> list[int]:
    async with get_connection() as db:
        async with db.execute(
            "SELECT user_id FROM users WHERE role = 'moderator' AND is_blocked = 0"
        ) as cursor:
            return [row[0] for row in await cursor.fetchall()]


async def upsert_pending_account(username: str, nickname: str, role: str) -> None:
    clean = username.lstrip("@").strip().lower()
    async with get_connection() as db:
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


async def get_pending_accounts(role: str | None = None) -> list[dict]:
    async with get_connection() as db:
        if role:
            async with db.execute(
                "SELECT * FROM pending_accounts WHERE role = ? ORDER BY id DESC", (role,)
            ) as c:
                return [dict(r) for r in await c.fetchall()]
        async with db.execute("SELECT * FROM pending_accounts ORDER BY id DESC") as c:
            return [dict(r) for r in await c.fetchall()]


async def delete_pending_account(pending_id: int) -> None:
    async with get_connection() as db:
        await db.execute("DELETE FROM pending_accounts WHERE id = ?", (pending_id,))
        await db.commit()


async def update_student_profile(user_id: int, student_name: str, categories: list[str]) -> None:
    cats_str = ",".join(categories)
    async with get_connection() as db:
        await db.execute(
            """
            UPDATE users
            SET role = 'student',
                nickname = COALESCE(nickname, ?),
                student_name = ?,
                categories = ?
            WHERE user_id = ?
            """,
            (student_name, student_name, cats_str, user_id),
        )
        await db.commit()


async def update_student_categories(user_id: int, categories: list[str]) -> None:
    cats_str = ",".join(categories)
    async with get_connection() as db:
        await db.execute(
            "UPDATE users SET categories = ? WHERE user_id = ?", (cats_str, user_id)
        )
        await db.commit()


async def set_user_blocked(user_id: int, blocked: bool) -> None:
    async with get_connection() as db:
        await db.execute(
            "UPDATE users SET is_blocked = ? WHERE user_id = ?",
            (1 if blocked else 0, user_id),
        )
        await db.commit()


async def delete_user_data(user_id: int) -> None:
    async with get_connection() as db:
        await db.execute("DELETE FROM question_assignments WHERE student_id = ?", (user_id,))
        await db.execute("DELETE FROM answers WHERE student_id = ?", (user_id,))
        await db.execute("DELETE FROM questions WHERE schoolkid_id = ?", (user_id,))
        await db.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        await db.commit()


# =====================================================================
# Settings
# =====================================================================

async def get_setting(key: str, default: str | None = None) -> str | None:
    async with get_connection() as db:
        async with db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else default


async def set_setting(key: str, value: str) -> None:
    async with get_connection() as db:
        await db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await db.commit()


async def get_int_setting(key: str, default: int) -> int:
    val = await get_setting(key)
    if val is None:
        return default
    try:
        return int(val)
    except ValueError:
        return default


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


# =====================================================================
# Questions & Assignments
# =====================================================================

async def create_question(schoolkid_id: int, category: str, text: str) -> int:
    async with get_connection() as db:
        async with db.execute(
            """
            INSERT INTO questions (schoolkid_id, category, text, status, created_at)
            VALUES (?, ?, ?, 'Очікує перевірки', ?)
            """,
            (schoolkid_id, category, text, utc_now().isoformat()),
        ) as cursor:
            q_id = cursor.lastrowid
        await db.commit()
        return int(q_id)


async def get_question(q_id: int) -> dict | None:
    async with get_connection() as db:
        async with db.execute("SELECT * FROM questions WHERE id = ?", (q_id,)) as c:
            row = await c.fetchone()
            return dict(row) if row else None


async def list_pending_questions(limit: int = 10) -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            "SELECT id, category, text FROM questions WHERE status = 'Очікує перевірки' ORDER BY id ASC LIMIT ?",
            (limit,),
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def list_question_statuses(limit: int, offset: int) -> tuple[list[dict], int]:
    placeholders = ",".join("?" for _ in APPROVED_ANSWER_STATUSES)
    async with get_connection() as db:
        async with db.execute("SELECT COUNT(*) FROM questions") as c:
            total = (await c.fetchone())[0]
        async with db.execute(
            f"""
            SELECT q.id, q.category, q.status,
                   (SELECT COUNT(*) FROM answers a
                    WHERE a.question_id = q.id AND a.status IN ({placeholders})) AS answer_count
            FROM questions q
            ORDER BY q.id DESC
            LIMIT ? OFFSET ?
            """,
            (*APPROVED_ANSWER_STATUSES, limit, offset),
        ) as c:
            rows = [dict(r) for r in await c.fetchall()]
    return rows, total


async def update_question_text_for_resubmit(
    q_id: int, schoolkid_id: int, text: str
) -> str | None:
    async with get_connection() as db:
        async with db.execute(
            "SELECT category, status FROM questions WHERE id = ? AND schoolkid_id = ?",
            (q_id, schoolkid_id),
        ) as c:
            row = await c.fetchone()
        if not row or row["status"] != "Потребує уточнення":
            return None
        await db.execute(
            "UPDATE questions SET text = ?, status = 'Очікує перевірки', moderator_comment = NULL WHERE id = ?",
            (text, q_id),
        )
        await db.commit()
        return row["category"]


async def approve_question(q_id: int) -> None:
    async with get_connection() as db:
        await db.execute(
            "UPDATE questions SET status = 'Схвалено', approved_at = ? WHERE id = ?",
            (utc_now().isoformat(), q_id),
        )
        await db.commit()


async def reject_question(q_id: int) -> None:
    async with get_connection() as db:
        await db.execute("UPDATE questions SET status = 'Відхилено' WHERE id = ?", (q_id,))
        await db.commit()


async def set_question_clarification(q_id: int, comment: str) -> None:
    async with get_connection() as db:
        await db.execute(
            "UPDATE questions SET status = 'Потребує уточнення', moderator_comment = ? WHERE id = ?",
            (comment, q_id),
        )
        await db.commit()


async def set_question_status(q_id: int, status: str) -> None:
    async with get_connection() as db:
        await db.execute("UPDATE questions SET status = ? WHERE id = ?", (status, q_id))
        await db.commit()


async def get_eligible_student_ids(q_id: int, category: str) -> list[int]:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT user_id, categories FROM users
            WHERE role = 'student'
              AND is_blocked = 0
              AND student_name IS NOT NULL
              AND categories IS NOT NULL
              AND user_id NOT IN (
                  SELECT student_id FROM question_assignments WHERE question_id = ?
              )
            """,
            (q_id,),
        ) as c:
            candidates = await c.fetchall()

    matched: list[int] = []
    for row in candidates:
        cats = [item.strip() for item in (row["categories"] or "").split(",") if item.strip()]
        if category in cats:
            matched.append(row["user_id"])
    return matched


async def record_question_assignments(q_id: int, student_ids: list[int]) -> None:
    if not student_ids:
        return
    now_iso = utc_now().isoformat()
    async with get_connection() as db:
        for st_id in student_ids:
            await db.execute(
                """
                INSERT OR IGNORE INTO question_assignments (question_id, student_id, status, assigned_at)
                VALUES (?, ?, 'sent', ?)
                """,
                (q_id, st_id, now_iso),
            )
        await db.execute(
            """
            UPDATE questions
            SET last_distributed_at = ?,
                status = CASE WHEN status = 'Схвалено' THEN 'Передано студентам' ELSE status END
            WHERE id = ?
            """,
            (now_iso, q_id),
        )
        await db.commit()


async def skip_question_for_student(q_id: int, student_id: int) -> None:
    async with get_connection() as db:
        await db.execute(
            """
            INSERT INTO question_assignments (question_id, student_id, status)
            VALUES (?, ?, 'skipped')
            ON CONFLICT(question_id, student_id) DO UPDATE SET status = 'skipped'
            """,
            (q_id, student_id),
        )
        await db.execute(
            "UPDATE questions SET status = 'Очікує відповіді' WHERE id = ? AND status = 'Передано студентам'",
            (q_id,),
        )
        await db.commit()


async def get_questions_for_redistribution() -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT q.id, q.category, q.text,
                   COALESCE(q.last_distributed_at, q.approved_at) AS last_dist
            FROM questions q
            WHERE q.status IN ('Схвалено', 'Передано студентам', 'Очікує відповіді')
              AND q.approved_at IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM answers a
                  WHERE a.question_id = q.id AND a.status != 'Відхилена'
              )
            """
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def get_open_approved_questions() -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT id, schoolkid_id, approved_at
            FROM questions
            WHERE status IN ('Схвалено', 'Передано студентам', 'Очікує відповіді')
              AND approved_at IS NOT NULL
            """
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def close_question_no_answer_if_idle(q_id: int) -> bool:
    """Close question as unanswered if no approved/pending answers remain."""
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT COUNT(*) FROM answers
            WHERE question_id = ?
              AND status IN ('Очікує перевірки', 'Потребує уточнення', 'Схвалена', 'Надіслана школяру')
            """,
            (q_id,),
        ) as c:
            active_answers = (await c.fetchone())[0]
        if active_answers > 0:
            return False
        await db.execute(
            "UPDATE questions SET status = 'Завершено без відповіді' WHERE id = ?",
            (q_id,),
        )
        await db.commit()
        return True


# =====================================================================
# Answers
# =====================================================================

async def create_answer(q_id: int, student_id: int, text: str) -> int:
    async with get_connection() as db:
        async with db.execute(
            """
            INSERT INTO answers (question_id, student_id, text, status, created_at)
            VALUES (?, ?, ?, 'Очікує перевірки', ?)
            """,
            (q_id, student_id, text, utc_now().isoformat()),
        ) as cursor:
            ans_id = cursor.lastrowid
        await db.execute(
            """
            INSERT INTO question_assignments (question_id, student_id, status)
            VALUES (?, ?, 'answered')
            ON CONFLICT(question_id, student_id) DO UPDATE SET status = 'answered'
            """,
            (q_id, student_id),
        )
        await db.commit()
        return int(ans_id)


async def get_answer(ans_id: int) -> dict | None:
    async with get_connection() as db:
        async with db.execute("SELECT * FROM answers WHERE id = ?", (ans_id,)) as c:
            row = await c.fetchone()
            return dict(row) if row else None


async def list_pending_answers(limit: int = 10) -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT a.id, a.question_id, q.category, q.text AS q_text,
                   COALESCE(u.student_name, 'Студент') AS student_name,
                   a.text AS ans_text
            FROM answers a
            JOIN questions q ON q.id = a.question_id
            LEFT JOIN users u ON u.user_id = a.student_id
            WHERE a.status = 'Очікує перевірки'
            ORDER BY a.id ASC
            LIMIT ?
            """,
            (limit,),
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def get_approved_answers_count(q_id: int) -> int:
    placeholders = ",".join("?" for _ in APPROVED_ANSWER_STATUSES)
    async with get_connection() as db:
        async with db.execute(
            f"SELECT COUNT(*) FROM answers WHERE question_id = ? AND status IN ({placeholders})",
            (q_id, *APPROVED_ANSWER_STATUSES),
        ) as c:
            row = await c.fetchone()
            return row[0] if row else 0


async def get_student_active_answer_status(q_id: int, student_id: int) -> str | None:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT status FROM answers
            WHERE question_id = ? AND student_id = ? AND status != 'Відхилена'
            LIMIT 1
            """,
            (q_id, student_id),
        ) as c:
            row = await c.fetchone()
            return row["status"] if row else None


async def update_answer_text_for_resubmit(
    ans_id: int, student_id: int, text: str
) -> dict | None:
    async with get_connection() as db:
        async with db.execute(
            "SELECT question_id, status FROM answers WHERE id = ? AND student_id = ?",
            (ans_id, student_id),
        ) as c:
            row = await c.fetchone()
        if not row or row["status"] != "Потребує уточнення":
            return None
        q_id = row["question_id"]
        async with db.execute(
            "SELECT category, text, status FROM questions WHERE id = ?", (q_id,)
        ) as qc:
            q_row = await qc.fetchone()
        if not q_row or q_row["status"] not in OPEN_QUESTION_STATUSES:
            return {"closed": True, "question_id": q_id}
        await db.execute(
            "UPDATE answers SET text = ?, status = 'Очікує перевірки', moderator_comment = NULL WHERE id = ?",
            (text, ans_id),
        )
        await db.commit()
        return {"closed": False, "question_id": q_id, "category": q_row["category"], "q_text": q_row["text"]}


async def approve_answer(ans_id: int) -> None:
    async with get_connection() as db:
        await db.execute("UPDATE answers SET status = 'Схвалена' WHERE id = ?", (ans_id,))
        await db.commit()


async def mark_answer_sent(ans_id: int, q_id: int, delivered: bool) -> None:
    async with get_connection() as db:
        if delivered:
            await db.execute(
                "UPDATE answers SET status = 'Надіслана школяру', sent_at = ? WHERE id = ?",
                (utc_now().isoformat(), ans_id),
            )
        await db.execute(
            "UPDATE questions SET status = 'Отримано відповідь' WHERE id = ?", (q_id,)
        )
        await db.commit()


async def reject_answer(ans_id: int) -> None:
    async with get_connection() as db:
        await db.execute("UPDATE answers SET status = 'Відхилена' WHERE id = ?", (ans_id,))
        await db.commit()


async def set_answer_clarification(ans_id: int, comment: str) -> None:
    async with get_connection() as db:
        await db.execute(
            "UPDATE answers SET status = 'Потребує уточнення', moderator_comment = ? WHERE id = ?",
            (comment, ans_id),
        )
        await db.commit()


# =====================================================================
# Logs, Violation Reports & Statistics
# =====================================================================

async def log_moderation_action(
    moderator_id: int,
    target_type: str,
    target_id: int,
    action: str,
    comment: str | None = None,
) -> None:
    async with get_connection() as db:
        await db.execute(
            """
            INSERT INTO moderation_logs (moderator_id, target_type, target_id, action, comment, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (moderator_id, target_type, target_id, action, comment, utc_now().isoformat()),
        )
        await db.commit()


async def list_moderation_logs(limit: int = 15) -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT moderator_id, target_type, target_id, action, comment, created_at
            FROM moderation_logs
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def create_violation_report(
    reporter_id: int,
    target_type: str,
    target_id: int,
    offender_id: int | None,
    reason: str,
) -> int:
    async with get_connection() as db:
        async with db.execute(
            """
            INSERT INTO violation_reports (reporter_id, target_type, target_id, offender_id, reason, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (reporter_id, target_type, target_id, offender_id, reason, utc_now().isoformat()),
        ) as cursor:
            report_id = cursor.lastrowid
        await db.commit()
        return int(report_id)


async def list_violation_reports(limit: int = 10) -> list[dict]:
    async with get_connection() as db:
        async with db.execute(
            """
            SELECT id, reporter_id, target_type, target_id, offender_id, reason, created_at
            FROM violation_reports
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ) as c:
            return [dict(r) for r in await c.fetchall()]


async def get_statistics() -> dict[str, int]:
    async with get_connection() as db:
        async def _count(query: str) -> int:
            async with db.execute(query) as c:
                return (await c.fetchone())[0]

        return {
            "schoolkids": await _count("SELECT COUNT(*) FROM users WHERE role = 'schoolkid'"),
            "students": await _count("SELECT COUNT(*) FROM users WHERE role = 'student'"),
            "total_q": await _count("SELECT COUNT(*) FROM questions"),
            "approved_q": await _count(
                """
                SELECT COUNT(*) FROM questions
                WHERE approved_at IS NOT NULL
                   OR status IN ('Схвалено', 'Передано студентам', 'Очікує відповіді', 'Отримано відповідь', 'Завершено без відповіді')
                """
            ),
            "rejected_q": await _count("SELECT COUNT(*) FROM questions WHERE status = 'Відхилено'"),
            "sent_ans": await _count(
                "SELECT COUNT(*) FROM answers WHERE status IN ('Схвалена', 'Надіслана школяру')"
            ),
            "no_ans": await _count(
                "SELECT COUNT(*) FROM questions WHERE status = 'Завершено без відповіді'"
            ),
        }
