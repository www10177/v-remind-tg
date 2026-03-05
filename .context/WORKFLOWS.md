# Core Workflows: V-Remind TG

## 1. Setting a Reminder
1.  **User Input**: Send voice "Remind me next Wed at 6pm to take HSR".
2.  **STT Pipeline**: Whisper transcribes -> LLM corrects typos.
3.  **LLM Intent**: Extracts `2026-03-11 18:00:00` + "Take HSR".
4.  **Local Save**: A `pending` record is written to `reminders` table with a UUID.
5.  **Scheduler**: APScheduler registers a job with that UUID.
6.  **Google Sync**: Since `delta > 24h`, an event is created in the "V-Remind" Google Calendar. The `google_event_id` is saved back to the DB.

## 2. Notification & Snooze
1.  **Trigger**: Time reached. `send_reminder_job` runs.
2.  **Notification**: User gets a Telegram message with 3 rows of snooze buttons + a "Close" button.
3.  **Interaction**: User clicks "+5m" then "Confirm".
4.  **Sync Update**: 
    - Original message is deleted.
    - If Google synced, the old event is deleted and a new one is created.
    - New `pending` reminder created in DB.
    - New job scheduled.

## 3. List & Management
1.  **Query**: User types `/list`.
2.  **DB Fetch**: Only `pending` reminders for this `chat_id` are shown.
3.  **Edit/Delete**: Interactive buttons allow renaming or canceling.
4.  **Sync Deletion**: Canceling a reminder via `/list` automatically triggers a `DELETE` request to Google Calendar API if linked.
