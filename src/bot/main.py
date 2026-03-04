import asyncio
import logging
import os
import uuid
from datetime import datetime, timedelta
import pytz
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, BotCommand
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from bot.database import (
    get_db_pool, init_db, is_user_whitelisted, add_whitelisted_user,
    db_add_reminder, db_get_pending_reminders, db_update_reminder_content, db_delete_reminder,
    db_get_reminder
)
from bot.llm import parse_user_intent
from bot.scheduler import (
    init_scheduler, add_reminder_to_scheduler, remove_job_from_scheduler, update_job_in_scheduler
)
from bot.stt import process_audio

# Load environment variables from .env file
load_dotenv()

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

tz = pytz.timezone('Asia/Taipei')

BOT_TOKEN = os.getenv("BOT_TOKEN")
PAIRING_PASSWORD = os.getenv("PAIRING_PASSWORD")

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is not set in the environment variables.")
if not PAIRING_PASSWORD:
    raise ValueError("PAIRING_PASSWORD is not set in the environment variables.")

# Initialize bot and dispatcher
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Global database pool
db_pool = None

async def delete_message_after_delay(message: Message, delay: int = 120):
    """在指定秒數後自動刪除訊息"""
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception as e:
        logger.warning(f"Could not auto-delete message: {e}")

class ReminderForm(StatesGroup):
    waiting_for_new_content = State()

async def process_user_text(chat_id: int, text: str, message: Message):
    """共用的 LLM 意圖處理邏輯 (文字與語音共用)"""
    await bot.send_chat_action(chat_id=chat_id, action="typing")
    
    try:
        parsed_intent = await parse_user_intent(text)
    except Exception as e:
        logger.error(f"Error during intent parsing: {e}")
        await message.answer(f"❌ 處理您的請求時發生錯誤：\n{str(e)}")
        return
    
    if parsed_intent.get("intent") == "reminder":
        trigger_time_str = parsed_intent.get("trigger_time")
        task_content = parsed_intent.get("task_content")
        
        try:
            # 1. 產生唯一的 UUID
            reminder_id = uuid.uuid4()
            # 2. 解析時間
            trigger_time = datetime.fromisoformat(trigger_time_str)
            
            # 3. 寫入資料庫 (reminders 表)
            await db_add_reminder(db_pool, reminder_id, chat_id, task_content, trigger_time)
            
            # 4. 加入排程器
            await add_reminder_to_scheduler(trigger_time, reminder_id, chat_id, task_content)
            
            # 格式化時間回傳給使用者
            formatted_time = trigger_time.strftime("%Y-%m-%d %H:%M:%S")
            reply_text = f"✅ 已成功為您設定提醒！\n📌 內容：{task_content}\n⏰ 時間：{formatted_time}"
            sent_msg = await message.answer(reply_text)
            # 兩分鐘後自動刪除確認訊息
            asyncio.create_task(delete_message_after_delay(sent_msg, 120))
        except Exception as e:
            logger.error(f"Failed to schedule reminder: {e}")
            await message.answer(f"抱歉，設定提醒時發生錯誤：{e}")
    else:
        # Just a normal chat response
        reply_text = parsed_intent.get("reply", "我不太確定您的意思。")
        await message.answer(reply_text)

@dp.message(CommandStart())
async def command_start_handler(message: Message) -> None:
    chat_id = message.chat.id
    if await is_user_whitelisted(db_pool, chat_id):
        await message.answer(
            f"你好，{message.from_user.full_name}！我是你的專屬提醒助手 V-Remind，你已經通過認證。\n"
            "你可以隨時輸入或用語音告訴我你想做什麼。\n"
            "想要查看或管理提醒列表，請輸入 /list"
        )
    else:
        await message.answer("請輸入配對密碼以啟用服務。")

# ----------------- 提醒列表與管理功能 (UUID 改裝版) -----------------
@dp.message(Command("list"))
async def list_reminders_handler(message: Message) -> None:
    chat_id = message.chat.id
    if not await is_user_whitelisted(db_pool, chat_id):
        return
    await show_reminders_list(chat_id, message.answer)

async def show_reminders_list(chat_id: int, send_or_edit_func):
    # 從我們的 reminders 表撈取資料，而不是從排程器撈
    reminders = await db_get_pending_reminders(db_pool, chat_id)
    if not reminders:
        await send_or_edit_func("📭 目前沒有設定任何提醒。")
        return
        
    keyboard = []
    for r in reminders:
        time_str = r['trigger_time'].strftime("%Y-%m-%d %H:%M")
        content_preview = r['content'][:15] + "..." if len(r['content']) > 15 else r['content']
        title = f"⏰ {time_str} | {content_preview}"
        # 使用 UUID 的 hex 字串作為 callback_data
        keyboard.append([InlineKeyboardButton(text=title, callback_data=f"view_{r['id'].hex}")])
        
    reply_markup = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await send_or_edit_func("📋 您的提醒列表：", reply_markup=reply_markup)

@dp.callback_query(F.data.startswith("view_"))
async def view_reminder_callback(callback: CallbackQuery):
    rem_id_hex = callback.data.split("view_")[1]
    rem_id = uuid.UUID(rem_id_hex)
    chat_id = callback.message.chat.id
    
    # 這裡現在會驗證 chat_id
    job = await db_get_reminder(db_pool, rem_id, chat_id)
    
    if not job:
        await callback.message.edit_text("❌ 找不到此提醒，可能已經執行或被刪除。")
        await callback.answer()
        return
        
    time_str = job['trigger_time'].strftime("%Y-%m-%d %H:%M:%S")
    text = f"📌 **提醒內容**：\n{job['content']}\n\n⏰ **時間**：{time_str}"
    
    keyboard = [
        [
            InlineKeyboardButton(text="✏️ 修改內容", callback_data=f"edit_{rem_id_hex}"),
            InlineKeyboardButton(text="🗑️ 刪除", callback_data=f"del_{rem_id_hex}")
        ],
        [
            InlineKeyboardButton(text="🔙 返回列表", callback_data="back_to_list")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(inline_keyboard=keyboard)
    await callback.message.edit_text(text, reply_markup=reply_markup, parse_mode="Markdown")
    await callback.answer()

@dp.callback_query(F.data == "back_to_list")
async def back_to_list_callback(callback: CallbackQuery):
    chat_id = callback.message.chat.id
    await show_reminders_list(chat_id, callback.message.edit_text)
    await callback.answer()

@dp.callback_query(F.data.startswith("del_"))
async def delete_reminder_callback(callback: CallbackQuery):
    rem_id_hex = callback.data.split("del_")[1]
    rem_id = uuid.UUID(rem_id_hex)
    chat_id = callback.message.chat.id
    
    # 1. 移除排程任務
    remove_job_from_scheduler(rem_id)
    # 2. 更新資料庫狀態為 'deleted' (驗證 chat_id)
    await db_delete_reminder(db_pool, rem_id, chat_id)
    
    await callback.answer("✅ 已成功刪除提醒！")
    await show_reminders_list(chat_id, callback.message.edit_text)

@dp.callback_query(F.data.startswith("snz_"))
async def snooze_reminder_callback(callback: CallbackQuery):
    data_parts = callback.data.split("_")
    mode = data_parts[1] # 'p' for preset, 'a' for adjust
    chat_id = callback.message.chat.id
    
    # --- 1. 處理自定義加減分鐘 (snz_a_min / snz_a_pls) ---
    if mode == "a":
        action = data_parts[2] # "min", "pls", "ok"
        current_mins = int(data_parts[3])
        rem_id_hex = data_parts[4]
        
        if action in ["min", "pls"]:
            # 調整分鐘數 (每次 5 分鐘，最小 1 分鐘)
            new_mins = max(1, current_mins - 5 if action == "min" else current_mins + 5)
            
            if new_mins == current_mins:
                await callback.answer()
                return
                
            # 更新按鈕介面 (原地修改)，匹配新的 3 row 佈局
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [
                    InlineKeyboardButton(text="⏳ 5m", callback_data=f"snz_p_5m_{rem_id_hex}"),
                    InlineKeyboardButton(text="⏳ 1h", callback_data=f"snz_p_1h_{rem_id_hex}"),
                    InlineKeyboardButton(text="⏳ 1d", callback_data=f"snz_p_1d_{rem_id_hex}")
                ],
                [
                    InlineKeyboardButton(text="➖", callback_data=f"snz_a_min_{new_mins}_{rem_id_hex}"),
                    InlineKeyboardButton(text=f"⏱ {new_mins} 分鐘", callback_data="ignore"),
                    InlineKeyboardButton(text="➕", callback_data=f"snz_a_pls_{new_mins}_{rem_id_hex}")
                ],
                [
                    InlineKeyboardButton(text="✅ 確定延後", callback_data=f"snz_a_ok_{new_mins}_{rem_id_hex}"),
                    InlineKeyboardButton(text="❌ 關閉", callback_data=f"cls_{rem_id_hex}")
                ]
            ])
            await callback.message.edit_reply_markup(reply_markup=keyboard)
            await callback.answer()
            return

    # --- 2. 處理正式延後動作 (Preset 或 OK) ---
    rem_id = None
    delta = None
    desc = ""
    
    if mode == "p": # Preset
        duration_str = data_parts[2]
        rem_id = uuid.UUID(data_parts[3])
        if duration_str == "5m":
            delta = timedelta(minutes=5)
            desc = "5 分鐘"
        elif duration_str == "1h":
            delta = timedelta(hours=1)
            desc = "1 小時"
        elif duration_str == "1d":
            delta = timedelta(days=1)
            desc = "1 天"
    elif mode == "a" and data_parts[2] == "ok": # Custom OK
        mins = int(data_parts[3])
        rem_id = uuid.UUID(data_parts[4])
        delta = timedelta(minutes=mins)
        desc = f"{mins} 分鐘"

    if not delta or not rem_id:
        await callback.answer("不明的操作。")
        return

    # 從資料庫撈取原始提醒內容
    old_rem = await db_get_reminder(db_pool, rem_id, chat_id)
    if not old_rem:
        await callback.answer("❌ 找不到原始提醒紀錄。", show_alert=True)
        return
        
    content = old_rem['content']
    new_time = datetime.now(tz) + delta
    
    # 建立新提醒
    new_rem_id = uuid.uuid4()
    await db_add_reminder(db_pool, new_rem_id, chat_id, content, new_time)
    await add_reminder_to_scheduler(new_time, new_rem_id, chat_id, content)
    
    # 【核心優化】：收回 (刪除) 原本的提醒訊息，保持對話乾淨
    try:
        await callback.message.delete()
    except Exception as e:
        logger.warning(f"Could not delete message: {e}")
        # 如果無法刪除 (例如超過 48 小時)，則僅移除按鈕
        await callback.message.edit_reply_markup(reply_markup=None)
        
    sent_msg = await callback.message.answer(f"💤 已為您延後 {desc} 提醒：\n📌 {content}\n⏰ 新時間：{new_time.strftime('%Y-%m-%d %H:%M:%S')}")
    # 兩分鐘後自動刪除確認訊息
    asyncio.create_task(delete_message_after_delay(sent_msg, 120))
    await callback.answer(f"已延後 {desc}")

@dp.callback_query(F.data.startswith("cls_"))
async def close_reminder_callback(callback: CallbackQuery):
    # 只需要移除按鈕即可表示已讀/關閉
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
        await callback.answer("已關閉提醒")
    except Exception as e:
        logger.error(f"Failed to close reminder: {e}")
        await callback.answer()

@dp.callback_query(F.data.startswith("edit_"))
async def edit_reminder_callback(callback: CallbackQuery, state: FSMContext):
    rem_id_hex = callback.data.split("edit_")[1]
    await state.update_data(edit_rem_id_hex=rem_id_hex)
    await state.set_state(ReminderForm.waiting_for_new_content)
    await callback.message.edit_text("✏️ 請直接輸入新的提醒內容：\n*(輸入 /cancel 取消)*")
    await callback.answer()

@dp.message(Command("cancel"))
async def cancel_handler(message: Message, state: FSMContext) -> None:
    if await state.get_state():
        await state.clear()
        await message.answer("🚫 修改操作已取消。")
        await show_reminders_list(message.chat.id, message.answer)

@dp.message(ReminderForm.waiting_for_new_content, F.text)
async def process_new_content(message: Message, state: FSMContext):
    data = await state.get_data()
    rem_id = uuid.UUID(data.get("edit_rem_id_hex"))
    new_content = message.text
    chat_id = message.chat.id
    
    # 1. 更新資料庫 (驗證 chat_id)
    await db_update_reminder_content(db_pool, rem_id, chat_id, new_content)
    # 2. 更新排程器
    update_job_in_scheduler(rem_id, chat_id, new_content)
    
    sent_msg = await message.answer(f"✅ 提醒內容已更新。")
    # 兩分鐘後自動刪除確認訊息
    asyncio.create_task(delete_message_after_delay(sent_msg, 120))
    await state.clear()
    await show_reminders_list(chat_id, message.answer)
# ------------------------------------------------------

@dp.message(F.voice | F.audio)
async def voice_message_handler(message: Message, state: FSMContext) -> None:
    if await state.get_state():
        await state.clear()
    chat_id = message.chat.id
    if not await is_user_whitelisted(db_pool, chat_id):
        await message.answer("請輸入配對密碼以啟用服務。")
        return
    await bot.send_chat_action(chat_id=chat_id, action="typing")
    voice = message.voice or message.audio
    temp_filename = f"temp_{uuid.uuid4()}.ogg"
    try:
        file = await bot.get_file(voice.file_id)
        await bot.download_file(file.file_path, temp_filename)
        await message.answer("🎙 正在辨識您的語音...")
        text = await process_audio(temp_filename)
        if not text:
            await message.answer("❌ 抱歉，我無法辨識這段語音。")
            return
        await message.answer(f"🗣 語音辨識結果：\n「{text}」")
        await process_user_text(chat_id, text, message)
    except Exception as e:
        logger.error(f"Voice processing error: {e}")
        await message.answer(f"處理語音時發生錯誤：{e}")
    finally:
        if os.path.exists(temp_filename):
            os.remove(temp_filename)

@dp.message(F.text)
async def main_message_handler(message: Message) -> None:
    chat_id = message.chat.id
    username = message.from_user.username or ""
    first_name = message.from_user.first_name or ""
    text = message.text or ""
    is_whitelisted = await is_user_whitelisted(db_pool, chat_id)
    if is_whitelisted:
        try:
            await process_user_text(chat_id, text, message)
        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            await message.answer(f"❌ 發生未預期的錯誤：\n{str(e)}")
    else:
        if text.strip() == PAIRING_PASSWORD:
            await add_whitelisted_user(db_pool, chat_id, username, first_name)
            await message.answer("🎉 配對成功！你現在可以開始使用助手功能了。")
        else:
            await message.answer("❌ 密碼錯誤，請輸入正確的配對密碼以啟用服務。")

async def main():
    global db_pool
    logger.info("Connecting to database...")
    db_pool = await get_db_pool()
    await init_db(db_pool)
    logger.info("Initializing scheduler...")
    init_scheduler(bot, db_pool)
    logger.info("Starting bot polling...")
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="重新啟動/查看狀態"),
            BotCommand(command="list", description="管理我的提醒列表"),
            BotCommand(command="cancel", description="取消當前操作")
        ])
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await db_pool.close()

if __name__ == "__main__":
    asyncio.run(main())
