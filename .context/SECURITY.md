# Security & Isolation: V-Remind TG

## Multi-User Isolation
- **`chat_id` Bound**: Every query to the `reminders` table includes a `WHERE chat_id = ...` clause. This ensures no user can see or modify another's data.
- **UUID Primary Keys**: Random 128-bit IDs prevent ID guessing attacks.

## Access Control
- **Pairing Password**: New users must enter a global password set in `.env` to be added to the `whitelisted_users` table. All other messages are ignored.
- **Docker Secrets**: Database passwords and API keys are stored in a `.env` file (which is git-ignored) and passed to the container.

## API Safety
- **OAuth2 PKCE**: Implemented to prevent authorization code injection during Google login.
- **Sensitive Data Scrubbing**: Ephemeral messages (like "Reminder set!") are automatically deleted after 2 minutes to keep the user's chat history clean and secure.
