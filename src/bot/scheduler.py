import os
import logging
import uuid
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from pytz import timezone

logger = logging.getLogger(__name__)

scheduler = None
bot_instance = None
# 我們需要存取資料庫 pool 來更新狀態
db_pool_instance = None

def init_scheduler(bot, db_pool):
    global scheduler, bot_instance, db_pool_instance
    bot_instance = bot
    db_pool_instance = db_pool
    
    user = os.getenv("POSTGRES_USER", "botuser")
    password = os.getenv("POSTGRES_PASSWORD", "botpassword123!")
    database = os.getenv("POSTGRES_DB", "botdb")
    host = os.getenv("POSTGRES_HOST", "db")
    port = os.getenv("POSTGRES_PORT", "5432")
    
    db_url = f"postgresql+psycopg2://{user}:{password}@{host}:{port}/{database}"
    
    jobstores = {
        'default': SQLAlchemyJobStore(url=db_url)
    }
    job_defaults = {
        'coalesce': False,
        'max_instances': 3,
        'misfire_grace_time': None
    }
    
    tz = timezone('Asia/Taipei')
    
    scheduler = AsyncIOScheduler(
        jobstores=jobstores,
        job_defaults=job_defaults,
        timezone=tz
    )
    
    scheduler.start()
    logger.info("Scheduler started.")

async def send_reminder_job(reminder_id: uuid.UUID, chat_id: int, task_content: str):
    global bot_instance, db_pool_instance
    from bot.database import db_update_reminder_status
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
    
    if bot_instance:
        # 初始自定義延後時間設為 10 分鐘
        default_mins = 10
        rem_id_hex = reminder_id.hex
        
        # 建立三層按鈕選單
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            # 第一行：快速預設
            [
                InlineKeyboardButton(text="⏳ 5m", callback_data=f"snz_p_5m_{rem_id_hex}"),
                InlineKeyboardButton(text="⏳ 1h", callback_data=f"snz_p_1h_{rem_id_hex}"),
                InlineKeyboardButton(text="⏳ 1d", callback_data=f"snz_p_1d_{rem_id_hex}")
            ],
            # 第二行：自定義調整 [ - ] [ X 分鐘 ] [ + ] [ OK ]
            [
                InlineKeyboardButton(text="➖", callback_data=f"snz_a_min_{default_mins}_{rem_id_hex}"),
                InlineKeyboardButton(text=f"⏱ {default_mins} 分鐘", callback_data="ignore"),
                InlineKeyboardButton(text="➕", callback_data=f"snz_a_pls_{default_mins}_{rem_id_hex}"),
                InlineKeyboardButton(text="✅ 確定", callback_data=f"snz_a_ok_{default_mins}_{rem_id_hex}")
            ],
            # 第三行：關閉
            [
                InlineKeyboardButton(text="❌ 關閉提醒", callback_data=f"cls_{rem_id_hex}")
            ]
        ])
        
        try:
            await bot_instance.send_message(
                chat_id=chat_id, 
                text=f"⏰ 提醒您：{task_content}",
                reply_markup=keyboard
            )
            logger.info(f"Reminder sent successfully for ID: {reminder_id}")
            
            # 發送成功，更新資料庫狀態為 'sent'
            if db_pool_instance:
                await db_update_reminder_status(db_pool_instance, reminder_id, 'sent')
                
        except Exception as e:
            logger.error(f"Failed to send reminder {reminder_id}: {e}")
            # 如果發送失敗，更新狀態為 'failed'
            if db_pool_instance:
                await db_update_reminder_status(db_pool_instance, reminder_id, 'failed')

async def add_reminder_to_scheduler(run_date, reminder_id: uuid.UUID, chat_id: int, task_content: str):
    """將提醒加入排程器"""
    global scheduler
    if scheduler:
        scheduler.add_job(
            send_reminder_job,
            'date',
            run_date=run_date,
            args=[reminder_id, chat_id, task_content],
            id=str(reminder_id) # 使用 UUID 作為 Job ID，確保唯一性
        )
        logger.info(f"Added job {reminder_id} to scheduler for {run_date}")

def remove_job_from_scheduler(reminder_id: uuid.UUID):
    """從排程器移除任務"""
    global scheduler
    if scheduler:
        try:
            scheduler.remove_job(str(reminder_id))
            return True
        except:
            return False

def update_job_in_scheduler(reminder_id: uuid.UUID, chat_id: int, new_content: str):
    """更新排程器內的任務內容"""
    global scheduler
    if scheduler:
        try:
            scheduler.modify_job(str(reminder_id), args=[reminder_id, chat_id, new_content])
            return True
        except:
            return False
