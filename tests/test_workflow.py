from __future__ import annotations

import importlib
import os
import tempfile
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

import aiosqlite
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User


class _FakeBot:
    def __init__(self, sent_texts: list[str]) -> None:
        self.id = 777
        self._sent_texts = sent_texts

    async def __call__(self, method, **kwargs):
        self._sent_texts.append(getattr(method, "text", ""))
        return MagicMock()


class TestUniBridgeWorkflow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="unibridge_test_")
        self.db_path = os.path.join(self._tmp.name, "test.db")
        self._prev_env = {
            k: os.environ.get(k) for k in ("DATABASE_PATH", "ADMIN_IDS", "BOT_TOKEN")
        }
        os.environ["DATABASE_PATH"] = self.db_path
        os.environ["ADMIN_IDS"] = "999001"
        os.environ["BOT_TOKEN"] = "123:test"

        # Seed legacy schema first to verify non-destructive migration
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE users (
                    user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT,
                    role TEXT, student_name TEXT, categories TEXT,
                    is_blocked INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE questions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, schoolkid_id INTEGER,
                    category TEXT, text TEXT, status TEXT DEFAULT 'очікує перевірки',
                    moderator_comment TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE answers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, question_id INTEGER,
                    student_id INTEGER, text TEXT, status TEXT DEFAULT 'очікує перевірки',
                    moderator_comment TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await db.commit()

        import app.config as cfg

        importlib.reload(cfg)
        import app.database as db_mod
        import main as main_mod

        importlib.reload(db_mod)
        importlib.reload(main_mod)

        self.db = db_mod
        self.main = main_mod
        await self.db.init_db()

        from app.handlers import admin, moderation, schoolkid, start, student
        from app.middlewares import BlockedUserMiddleware
        from app.services import scheduler

        self.admin = admin
        self.moderation = moderation
        self.schoolkid = schoolkid
        self.start = start
        self.student = student
        self.scheduler = scheduler
        self.BlockedUserMiddleware = BlockedUserMiddleware

        self.storage = MemoryStorage()
        self.bot = MagicMock()
        self.bot.id = 777
        self.bot.send_message = AsyncMock()
        self.bot.edit_message_text = AsyncMock()

    async def asyncTearDown(self) -> None:
        for k, v in self._prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def _ctx(self, uid: int) -> FSMContext:
        return FSMContext(
            storage=self.storage,
            key=StorageKey(bot_id=self.bot.id, chat_id=uid, user_id=uid),
        )

    @staticmethod
    def _user(uid: int, username: str = "u", full_name: str = "User"):
        u = MagicMock()
        u.id = uid
        u.username = username
        u.full_name = full_name
        return u

    def _msg(self, uid: int, text: str | None = "hi", username: str = "u", full_name: str = "User"):
        msg = MagicMock(spec=Message)
        msg.bot = self.bot
        msg.from_user = self._user(uid, username, full_name)
        msg.chat = MagicMock()
        msg.chat.id = uid
        msg.message_id = 100
        msg.text = text
        msg.answer = AsyncMock()
        return msg

    def _cb(self, uid: int, data: str, username: str = "u", full_name: str = "User"):
        cb = MagicMock(spec=CallbackQuery)
        cb.bot = self.bot
        cb.from_user = self._user(uid, username, full_name)
        cb.data = data
        cb.message = self._msg(uid, None, username, full_name)
        cb.message.edit_text = AsyncMock()
        cb.message.edit_reply_markup = AsyncMock()
        cb.answer = AsyncMock()
        return cb

    async def test_end_to_end_bot_lifecycle(self) -> None:
        # 1. Admin auto-menu
        await self.db.get_or_create_user(999001, "adm", "Admin")
        adm_msg = self._msg(999001, "/start", "adm", "Admin")
        await self.start.cmd_start(adm_msg, self._ctx(999001))
        self.assertIn("адміністраторе", adm_msg.answer.call_args.args[0])

        # 2. Schoolkid registration with nickname
        await self.db.get_or_create_user(1001, "sk1", "Schoolkid")
        await self.start.choose_schoolkid(self._cb(1001, "role_schoolkid"), self._ctx(1001))
        await self.schoolkid.schoolkid_save_nickname(self._msg(1001, "Сашко"), self._ctx(1001))
        u1 = await self.db.get_user(1001)
        self.assertEqual(u1["role"], "schoolkid")
        self.assertEqual(u1["nickname"], "Сашко")

        # 3. 4 Students onboard into 'Гуртожиток'
        for sid in (2001, 2002, 2003, 2004):
            await self.db.get_or_create_user(sid, f"st{sid}", f"Student {sid}")
            await self.start.choose_student(self._cb(sid, "role_student"), self._ctx(sid))
            await self.student.student_save_name(self._msg(sid, f"Ім'я{sid}"), self._ctx(sid))
            cb_empty = self._cb(sid, "st_cat_done")
            await self.student.student_toggle_category(cb_empty, self._ctx(sid))
            self.assertTrue(cb_empty.answer.call_args.kwargs.get("show_alert"))
            await self.student.student_toggle_category(self._cb(sid, "st_cat_1"), self._ctx(sid))
            await self.student.student_toggle_category(self._cb(sid, "st_cat_done"), self._ctx(sid))

        # 4. Appoint moderator & pre-register pending account
        await self.db.get_or_create_user(3001, "mod1", "Mod")
        await self.admin.admin_mod_add_execute(self._msg(999001, "3001"), self._ctx(999001))
        self.assertEqual((await self.db.get_user(3001))["role"], "moderator")

        await self.admin.admin_register_account_nick(
            self._msg(999001, "@future_mod"), self._ctx(999001)
        )
        await self.admin.admin_register_account_role(
            self._cb(999001, "adm_reg_role_moderator"), self._ctx(999001)
        )
        role_future, _ = await self.db.get_or_create_user(4001, "future_mod", "Future Mod")
        self.assertEqual(role_future, "moderator")

        # 5. Question submission (non-text rejected; free length accepted) + clarify + approve
        await self.schoolkid.schoolkid_choose_category(self._cb(1001, "cat_1"), self._ctx(1001))
        m_nontext = self._msg(1001, None)
        await self.schoolkid.schoolkid_receive_question(m_nontext, self._ctx(1001))
        self.assertIn("лише текстові", m_nontext.answer.call_args.args[0])

        await self.schoolkid.schoolkid_receive_question(self._msg(1001, "Коротко?"), self._ctx(1001))
        self.assertEqual((await self.db.get_question(1))["status"], "Очікує перевірки")

        await self.moderation.moderate_question(self._cb(3001, "mod_q_cl_1"), self._ctx(3001))
        await self.moderation.process_mod_comment(self._msg(3001, "Уточни корпус"), self._ctx(3001))
        self.assertEqual((await self.db.get_question(1))["status"], "Потребує уточнення")

        await self.schoolkid.schoolkid_receive_clarification(
            self._msg(1001, "Гуртожиток №3?"), self._ctx(1001)
        )
        await self.moderation.moderate_question(self._cb(3001, "mod_q_app_1"), self._ctx(3001))
        self.assertEqual((await self.db.get_question(1))["status"], "Передано студентам")

        # 6. Redistribution after timeout reaches 4th student
        async with aiosqlite.connect(self.db_path) as db:
            old_time = (self.db.utc_now() - timedelta(hours=25)).isoformat()
            await db.execute("UPDATE questions SET last_distributed_at = ? WHERE id = 1", (old_time,))
            await db.commit()
        await self.scheduler.process_scheduled_tasks(self.bot)
        async with aiosqlite.connect(self.db_path) as db:
            cnt = (
                await (await db.execute("SELECT COUNT(*) FROM question_assignments WHERE question_id = 1")).fetchone()
            )[0]
        self.assertEqual(cnt, 4)

        # 7. Answers & 3-approved-answer limit
        for sid in (2001, 2002, 2003, 2004):
            await self.student.student_answer_question(self._cb(sid, "answer_q_1"), self._ctx(sid))
            await self.student.student_receive_answer(self._msg(sid, f"Так, є ({sid})"), self._ctx(sid))

        for ans_id in (1, 2, 3):
            await self.moderation.moderate_answer(
                self._cb(3001, f"mod_ans_app_{ans_id}"), self._ctx(3001)
            )
        cb_4th = self._cb(3001, "mod_ans_app_4")
        await self.moderation.moderate_answer(cb_4th, self._ctx(3001))
        self.assertIn("3 схвалені відповіді", cb_4th.answer.call_args.args[0])

        # 8. 5-day expiry waits while answer is pending moderation
        async with aiosqlite.connect(self.db_path) as db:
            six_days_ago = (self.db.utc_now() - timedelta(days=6)).isoformat()
            await db.execute(
                "INSERT INTO questions (schoolkid_id, category, text, status, approved_at) "
                "VALUES (1001, 'Інше', 'Питання 2', 'Очікує відповіді', ?)",
                (six_days_ago,),
            )
            await db.execute(
                "INSERT INTO answers (question_id, student_id, text, status) "
                "VALUES (2, 2001, 'На модерації', 'Очікує перевірки')"
            )
            await db.commit()

        await self.scheduler.process_scheduled_tasks(self.bot)
        self.assertEqual((await self.db.get_question(2))["status"], "Очікує відповіді")

        await self.moderation.moderate_answer(self._cb(3001, "mod_ans_rej_5"), self._ctx(3001))
        self.assertEqual((await self.db.get_question(2))["status"], "Завершено без відповіді")

        # 9. Blocked middleware & stats
        mw = self.BlockedUserMiddleware()
        await self.db.set_user_blocked(1001, True)
        blocked_msg = self._msg(1001, "Поставити питання")
        called = False

        async def dummy_handler(ev, data):
            nonlocal called
            called = True

        await mw(dummy_handler, blocked_msg, {})
        self.assertFalse(called)
        self.assertIn("обмежено", blocked_msg.answer.call_args.args[0])

        stats = await self.db.get_statistics()
        self.assertEqual(stats["sent_ans"], 3)
        self.assertEqual(stats["no_ans"], 1)

    async def test_dispatcher_menu_escapes_active_admin_state(self) -> None:
        await self.db.get_or_create_user(999001, "adm", "Admin")
        dp = self.main.build_dispatcher()
        # Inject in-memory storage onto dispatcher for test isolation
        dp.fsm.storage = self.storage
        adm_ctx = self._ctx(999001)

        for idx, cmd_text in enumerate(["/help", "/cancel", "Налаштування"], start=1):
            await adm_ctx.set_state(self.admin.AdminState.waiting_for_new_mod_id)
            upd = Update(
                update_id=idx,
                message=Message(
                    message_id=idx,
                    date=self.db.utc_now(),
                    chat=Chat(id=999001, type="private"),
                    from_user=User(id=999001, is_bot=False, first_name="Admin"),
                    text=cmd_text,
                ),
            )
            sent_texts: list[str] = []
            await dp.feed_update(_FakeBot(sent_texts), upd)
            self.assertTrue(sent_texts)
            self.assertNotIn("лише з цифр", sent_texts[0])
