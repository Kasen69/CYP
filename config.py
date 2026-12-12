import os
import re
from dotenv import load_dotenv

# Локальний .env не перекриває змінні середовища, передані платформою (Northflank)
load_dotenv(override=False)


def _clean_env(name: str, default: str = "") -> str:
    val = os.getenv(name, default).strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        val = val[1:-1].strip()
    return val


def _parse_admin_ids() -> list[int]:
    raw = _clean_env("ADMIN_IDS") or _clean_env("ADMIN_ID")
    if not raw:
        return []
    tokens = re.split(r"[\s,;]+", raw.strip("[]()"))
    ids: list[int] = []
    for token in tokens:
        if token.isdigit():
            uid = int(token)
            if uid not in ids:
                ids.append(uid)
    return ids


def _resolve_db_path() -> str:
    path = _clean_env("DATABASE_PATH", "unibridge.db") or "unibridge.db"
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


BOT_TOKEN = _clean_env("BOT_TOKEN")
DB_NAME = _resolve_db_path()
ADMIN_IDS = _parse_admin_ids()

_raw_port = _clean_env("PORT")
PORT: int | None = int(_raw_port) if _raw_port.isdigit() else None

CATEGORIES = [
    "НМТ і вступ",
    "Гуртожиток",
    "Студентське життя",
    "Інше",
]

DEFAULT_RULES_SCHOOLKID = (
    "📋 Кілька простих правил, щоб усім тут було комфортно\n\n"
    "✍️ Пиши текстом — від 20 до 1000 символів. Цього вистачить, щоб пояснити, що тебе хвилює, і не написати цілий твір 🙂\n"
    "🎯 Одне запитання — одна тема. Хочеш дізнатися і про НМТ, і про гуртожиток? Просто надішли два окремі запитання.\n"
    "💬 Чим конкретніше питаєш, тим кращу відповідь отримаєш. «Як там у гуртожитку?» — це складно. «Чи можна в гуртожитку готувати їжу?» — вже інша справа.\n"
    "🙅 Без спаму і повторів. Одне й те саме запитання кілька разів швидше не допоможе — студенти вже над ним думають.\n"
    "🤝 Будь ввічливим. Образи, погрози, реклама і непристойності тут не проходять.\n"
    "🔒 Не пиши свій номер, адресу чи інші контакти. Усе спілкування — тільки через бот, так безпечніше.\n"
    "👀 Кожне запитання спершу читає модератор. Якщо воно порушує правила — його не пропустять.\n"
    "⛔ Хто постійно порушує правила, може втратити доступ до бота."
)

DEFAULT_RULES_STUDENT = (
    "📋 Правила для студентів\n"
    "Дякуємо, що ти з нами! Ось що варто пам’ятати 👇\n\n"
    "✍️ Відповідай текстом — від 20 до 3000 символів. Можна коротко, можна розгорнуто, головне — по суті.\n"
    "🧠 Говори про те, що знаєш сам. Немає досвіду в темі — сміливо тисни «Пропустити», запитання дістанеться іншим.\n"
    "🏠 «Гуртожиток» — лише для тих, хто там жив або живе. Школярам важливий реальний досвід, а не чутки.\n"
    "🤝 Пиши так, як хотів би, щоб відповіли тобі колись. Ввічливо, чесно, без образ, реклами й непристойностей.\n"
    "🔒 Не проси в школярів контакти і не залишай свої. Усе спілкування — тільки через бот.\n"
    "👀 Кожну відповідь перевіряє модератор. Іноді він може попросити щось уточнити — це нормально.\n"
    "⛔ За постійні порушення доступ до бота можуть обмежити."
)

DEFAULT_RULES_DATA = (
    "🔒 Про твої дані\n"
    "Ми зберігаємо твої запитання, відповіді й роль — без цього бот просто не працюватиме. Контакти школярів студенти не бачать.\n"
    "Хочеш, щоб твої дані видалили? Напиши адміністрації проєкту — допоможемо."
)

DEFAULT_SETTINGS = {
    "max_questions_per_day": "5",
    "question_cooldown_seconds": "60",
    "redistribution_hours": "24",
    "wait_days": "5",
    "rules_schoolkid": DEFAULT_RULES_SCHOOLKID,
    "rules_student": DEFAULT_RULES_STUDENT,
    "rules_data": DEFAULT_RULES_DATA,
}
