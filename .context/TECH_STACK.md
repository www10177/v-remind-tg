# Tech Stack: V-Remind TG

## Language & Environment
- **Python 3.11**: Primary development language.
- **Docker & Docker Compose**: Containerization and orchestration.
- **uv**: Modern, fast Python package manager and build tool.

## Frameworks & Libraries
- **aiogram**: Asynchronous Telegram Bot API framework.
- **APScheduler**: Advanced Python Scheduler for handling time-based tasks.
- **faster-whisper**: High-performance local speech-to-text inference.
- **openai-python**: To interface with the self-hosted LiteLLM (OpenAI compatible).
- **aiohttp**: Used for the Google OAuth callback web server.
- **SQLAlchemy / asyncpg**: For database operations and job persistence.

## Infrastructure
- **PostgreSQL**: Reliable storage for users, reminders, and schedule persistence.
- **LiteLLM**: Unified API for LLM intent parsing and grammar correction.
- **Traefik**: Reverse proxy handling the `/reminder` subpath routing.
- **Hugging Face Mirror**: Configured (`hf-mirror.com`) for stable model downloads in Asia.
