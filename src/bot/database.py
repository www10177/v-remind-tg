import os
import asyncpg
import logging
import uuid

logger = logging.getLogger(__name__)

async def get_db_pool():
    user = os.getenv("POSTGRES_USER", "botuser")
    password = os.getenv("POSTGRES_PASSWORD", "botpass")
    database = os.getenv("POSTGRES_DB", "botdb")
    host = os.getenv("POSTGRES_HOST", "db")
    port = os.getenv("POSTGRES_PORT", "5432")

    dsn = f"postgresql://{user}:{password}@{host}:{port}/{database}"
    pool = await asyncpg.create_pool(dsn)
    return pool

async def init_db(pool):
    """Initialize database tables."""
    async with pool.acquire() as conn:
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS whitelisted_users (
                chat_id BIGINT PRIMARY KEY,
                username VARCHAR(255),
                first_name VARCHAR(255),
                added_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # 新增提醒事項主表
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS reminders (
                id UUID PRIMARY KEY,
                chat_id BIGINT NOT NULL,
                content TEXT NOT NULL,
                trigger_time TIMESTAMP WITH TIME ZONE NOT NULL,
                status VARCHAR(20) DEFAULT 'pending', -- pending, sent, failed, deleted
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        # 新增 Google Calendar 配置表
        await conn.execute('''
            CREATE TABLE IF NOT EXISTS google_configs (
                chat_id BIGINT PRIMARY KEY,
                token_json JSONB, -- 存儲 OAuth2 憑證
                calendar_id VARCHAR(255), -- 存儲本系統專用的日曆 ID
                code_verifier TEXT, -- 暫存 PKCE 金鑰
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        logger.info("Database initialized (reminders & google_configs tables verified).")

async def is_user_whitelisted(pool, chat_id: int) -> bool:
    """Check if a user is in the whitelist."""
    async with pool.acquire() as conn:
        result = await conn.fetchval(
            'SELECT 1 FROM whitelisted_users WHERE chat_id = $1',
            chat_id
        )
        return bool(result)

async def add_whitelisted_user(pool, chat_id: int, username: str, first_name: str):
    """Add a user to the whitelist."""
    async with pool.acquire() as conn:
        await conn.execute(
            '''
            INSERT INTO whitelisted_users (chat_id, username, first_name)
            VALUES ($1, $2, $3)
            ON CONFLICT (chat_id) DO NOTHING
            ''',
            chat_id, username, first_name
        )

# ----------------- 提醒事項 CRUD 操作 -----------------

async def db_add_reminder(pool, reminder_id: uuid.UUID, chat_id: int, content: str, trigger_time):
    """在資料庫建立一筆提醒紀錄"""
    async with pool.acquire() as conn:
        await conn.execute(
            '''
            INSERT INTO reminders (id, chat_id, content, trigger_time, status)
            VALUES ($1, $2, $3, $4, 'pending')
            ''',
            reminder_id, chat_id, content, trigger_time
        )

async def db_update_reminder_status(pool, reminder_id: uuid.UUID, status: str):
    """更新提醒紀錄的狀態 (例如改為 'sent')"""
    async with pool.acquire() as conn:
        await conn.execute(
            'UPDATE reminders SET status = $1 WHERE id = $2',
            status, reminder_id
        )

async def db_update_reminder_content(pool, reminder_id: uuid.UUID, chat_id: int, new_content: str):
    """更新提醒內容 (驗證 chat_id)"""
    async with pool.acquire() as conn:
        await conn.execute(
            'UPDATE reminders SET content = $1 WHERE id = $2 AND chat_id = $3',
            new_content, reminder_id, chat_id
        )

async def db_get_pending_reminders(pool, chat_id: int):
    """獲取某個使用者所有等待中的提醒"""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            '''
            SELECT id, content, trigger_time 
            FROM reminders 
            WHERE chat_id = $1 AND status = 'pending'
            ORDER BY trigger_time ASC
            ''',
            chat_id
        )
        return rows

async def db_get_reminder(pool, reminder_id: uuid.UUID, chat_id: int):
    """獲取單一提醒紀錄 (驗證 chat_id)"""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            'SELECT id, chat_id, content, trigger_time, status, google_event_id FROM reminders WHERE id = $1 AND chat_id = $2',
            reminder_id, chat_id
        )
        return row

async def db_delete_reminder(pool, reminder_id: uuid.UUID, chat_id: int):
    """軟刪除提醒紀錄 (驗證 chat_id)"""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE reminders SET status = 'deleted' WHERE id = $1 AND chat_id = $2",
            reminder_id, chat_id
        )

async def db_get_google_config(pool, chat_id: int):
    """獲取使用者的 Google 設定 (Token 與日曆 ID)"""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            'SELECT token_json, calendar_id FROM google_configs WHERE chat_id = $1',
            chat_id
        )
        return row
