# Module Architecture: V-Remind TG

The source code is organized under `src/bot/` to follow modern Python packaging standards.

## `main.py`
- **Entry Point**: Initializes the database, scheduler, web server, and bot polling.
- **Message Router**: Handles `/start`, `/list`, `/google_login`, and raw text/voice inputs.
- **Callback Handlers**: Manages interactive button clicks (snooze, delete, edit, Google OAuth).

## `database.py`
- **Tables**:
    - `whitelisted_users`: Authentication records via pairing password.
    - `reminders`: Core storage for all user tasks (uses UUID keys).
    - `google_configs`: OAuth tokens and dedicated `calendar_id` per user.
- **Operations**: CRUD for reminders and token management with `chat_id` isolation.

## `scheduler.py`
- **APScheduler Setup**: Uses `SQLAlchemyJobStore` for DB persistence.
- **Execution Logic**: `send_reminder_job` sends the notification + interactive snooze keyboard.
- **Atomic Operations**: Updates `reminders.status` only after successful Telegram delivery.

## `llm.py`
- **Intent Parsing**: Extracts time and content using a structured JSON prompt with CoT (Thinking).
- **STT Correction**: Refines raw Whisper output using LLM to fix Taiwanese-specific grammar and typos.

## `stt.py`
- **Processing**: Handles `.ogg` downloads and passes them to `faster-whisper`.
- **Optimization**: Hardcoded `zh` language and special "Taiwanese accent" initial prompt for higher accuracy.

## `google_cal.py`
- **API Wrapper**: Handles OAuth Flow, event insertion, and event deletion.
- **Auto-Provisioning**: Automatically creates a "V-Remind" calendar for first-time users.
