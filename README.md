# UniBridge — Anonymous Q&A Telegram Bot

[![CI](https://github.com/OWNER/UniBridge/actions/workflows/ci.yml/badge.svg)](https://github.com/OWNER/UniBridge/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)
![aiogram 3](https://img.shields.io/badge/aiogram-3.x-2CA5E0.svg)
![SQLite](https://img.shields.io/badge/SQLite-aiosqlite-003B57.svg)

**UniBridge** is an asynchronous Telegram bot that connects high-school students (**школярі**) with university students (**студенти**) through a moderated, privacy-preserving Q&A pipeline. Schoolkids ask questions about exams (НМТ), dormitories, and campus life without sharing personal contacts, while moderators review every question and answer before delivery.

---

## Architecture & Workflow

```mermaid
flowchart LR
    SK["🎒 Schoolkid"] -->|1. Submits question| MOD["🛡 Moderator"]
    MOD -->|2a. Clarification| SK
    MOD -->|2b. Approves| DIST["📣 Dispatcher (up to 3 random students)"]
    DIST -->|3. Question| ST["🎓 Students in category"]
    ST -->|4. Submits answer| MOD
    MOD -->|5. Approves answer| SK
    SCHED["⏱ Background Scheduler"] -.->|Redistribute / 5-day expiry| DIST
    ADM["⚙️ Admin"] -->|Users, Moderators, Stats, Settings| MOD
```

### Key Features

- **Role-Based Access Control (RBAC)**:
  - **Schoolkid (`schoolkid`)**: registers nickname, picks category, submits questions, receives up to 3 approved answers, and clarifies questions when requested.
  - **Student (`student`)**: sets display name & expertise categories, receives category-matched questions, answers or skips, and updates categories anytime.
  - **Moderator (`moderator`)**: reviews questions & answers, approves/rejects/requests clarifications, views question statuses, and escalates rule violations to admins.
  - **Administrator (`admin`)**: configured via `ADMIN_IDS` in environment; manages users (profile inspection, role updates, blocking, GDPR-style data deletion), pre-registers accounts by `@username` or Telegram ID, appoints/revokes moderators, inspects moderation logs & violation reports, views statistics, and configures categories/rules/timers.
- **Automated Question Lifecycle**:
  - Dispatches approved questions to up to 3 random eligible students in the selected category.
  - Background scheduler redistributes unanswered questions after `redistribution_hours` and closes unanswered questions after `wait_days` (default 5 days), deferring closure while an answer is still under moderation.
- **Resilient Persistence**:
  - Async SQLite storage via `aiosqlite` with automatic non-destructive schema migrations (`init_db()`).
- **Cloud-Ready (Northflank / Buildpacks)**:
  - Includes `Procfile`, `.python-version`, `PORT` HTTP healthcheck endpoint (`GET /health` → `200 OK`), and `DATABASE_PATH` directory auto-creation for persistent volumes.

---

## Project Structure

```text
UniBridge/
├── .github/workflows/ci.yml   # GitHub Actions (Ruff + Pytest)
├── app/
│   ├── config.py              # Typed runtime Settings loaded from env
│   ├── database.py            # Async SQLite repository & migrations
│   ├── texts.py               # Centralized bot message templates & rules
│   ├── handlers/              # Aiogram routers per role/domain
│   │   ├── admin.py
│   │   ├── moderation.py
│   │   ├── schoolkid.py
│   │   ├── start.py
│   │   └── student.py
│   ├── keyboards/             # Inline & persistent reply keyboards
│   │   ├── inline.py
│   │   └── reply.py
│   ├── middlewares/
│   │   └── blocked.py         # Global blocked-user enforcement
│   └── services/
│       ├── health.py          # Lightweight async HTTP healthcheck server
│       ├── scheduler.py       # Background redistribution & expiry worker
│       └── workflow.py        # Notification & student distribution logic
├── tests/
│   ├── test_config.py         # Env parsing & HTTP healthcheck tests
│   └── test_workflow.py       # End-to-end lifecycle & Dispatcher routing tests
├── main.py                    # Application entrypoint
├── Procfile                   # Northflank / Buildpack process definitions
├── pyproject.toml             # Pytest & Ruff configuration
├── requirements.txt           # Production dependencies
└── requirements-dev.txt       # Development & CI dependencies
```

---

## Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `BOT_TOKEN` | Yes | — | Telegram bot token from `@BotFather` |
| `ADMIN_IDS` | Yes | — | Comma-separated Telegram IDs of administrators (also supports `ADMIN_ID`) |
| `DATABASE_PATH` | No | `unibridge.db` | SQLite file path (e.g. `/data/unibridge.db` on a persistent volume) |
| `PORT` | No | — | If set, starts an HTTP healthcheck server on `0.0.0.0:$PORT` |

---

## Local Development

```bash
# 1. Clone and install dependencies
git clone https://github.com/OWNER/UniBridge.git
cd UniBridge
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

# 2. Configure environment
cp .env.example .env
# Edit .env with your BOT_TOKEN and ADMIN_IDS

# 3. Run tests
python -m unittest discover -s tests -v
# or: pytest -v

# 4. Start the bot
python main.py
```

---

## Deploying to Northflank

1. Create a **Combined Service** connected to this repository using **Buildpack** (`Procfile` defines both `web` and `worker`).
2. Add runtime environment variables (`BOT_TOKEN`, `ADMIN_IDS`, `DATABASE_PATH=/data/unibridge.db`) in **Environment / Secret Group**.
3. Attach a **Persistent Volume** mounted at `/data` so the SQLite database survives redeploys.

---

## License

Licensed under the [MIT License](LICENSE).
