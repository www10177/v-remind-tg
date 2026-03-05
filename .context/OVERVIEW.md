# Project Overview: V-Remind TG

**V-Remind TG** is a high-reliability, voice-enabled personal assistant bot for Telegram. Its primary mission is to manage reminders through natural language (text or voice) and sync them across local storage and Google Calendar.

## Core Purpose
The project evolved from a "General Purpose Assistant" into a specialized tool for:
1.  **Instant Reminders**: Quick voice/text memos that trigger Telegram notifications.
2.  **Calendar Integration**: Long-term event management synced to a dedicated Google Calendar.
3.  **Privacy & Control**: Fully self-hosted on a private NAS with multi-user isolation.

## Key Principles
- **Reliability First**: "Data can be late, but never lost." All reminders are persistent in PostgreSQL.
- **Clean UI**: Interactive buttons for snoozing/dismissing reminders; automatic deletion of ephemeral confirmation messages.
- **Local STT**: High-accuracy speech-to-text using `faster-whisper` running on CPU, optimized for Traditional Chinese (Taiwan).
