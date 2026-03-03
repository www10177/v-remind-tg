FROM python:3.11-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install system dependencies for asyncpg and compiling if needed
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Copy pyproject.toml and the rest of the application
COPY . .

# Install dependencies using uv into the system environment
RUN uv pip install --system .

# Run the application
ENV PYTHONPATH=/app/src
CMD ["python", "-m", "bot.main"]
