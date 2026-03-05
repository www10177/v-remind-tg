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
from aiohttp import web

from bot.database import (
    get_db_pool, init_db, is_user_whitelisted, add_whitelisted_user,
    db_add_reminder, db_get_pending_reminders, db_update_reminder_content, db_delete_reminder,
    db_get_reminder, db_get_google_config
)
from bot.google_cal import get_google_auth_flow, get_calendar_service, ensure_vremind_calendar, add_calendar_event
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
    
    if parsed_intent.get("intent") in ["reminder", "calendar"]:
        trigger_time_str = parsed_intent.get("trigger_time")
        task_content = parsed_intent.get("task_content")
        
        try:
            trigger_time = datetime.fromisoformat(trigger_time_str)
            now = datetime.now(tz)
            reminder_id = uuid.uuid4()
            
            # --- 1. 一律建立本地 Telegram 提醒 (確保時間到會發訊息) ---
            await db_add_reminder(db_pool, reminder_id, chat_id, task_content, trigger_time)
            await add_reminder_to_scheduler(trigger_time, reminder_id, chat_id, task_content)
            
            # --- 2. 若時間超過 24 小時，加碼同步到 Google Calendar ---
            is_synced = False
            google_msg = ""
            if (trigger_time - now) > timedelta(hours=24):
                g_config = await db_get_google_config(db_pool, chat_id)
                if g_config and g_config['token_json']:
                    link, event_id, new_token = await add_calendar_event(g_config['token_json'], task_content, trigger_time)
                    
                    # 存入 Google Event ID 以便未來連動刪除
                    async with db_pool.acquire() as conn:
                        await conn.execute('UPDATE reminders SET google_event_id = $1 WHERE id = $2', event_id, reminder_id)
                        if new_token != g_config['token_json']:
                            await conn.execute('UPDATE google_configs SET token_json = $1 WHERE chat_id = $2', new_token, chat_id)
                    
                    is_synced = True
                    google_msg = f"\n🗓️ 偵測到日期較遠，已同步至 Google 行事曆"

            # 格式化時間回傳給使用者 (確保轉為台北時間)
            local_trigger_time = trigger_time.astimezone(tz)
            formatted_time = local_trigger_time.strftime("%Y-%m-%d %H:%M:%S")
            reply_text = f"✅ 已成功設定提醒！{google_msg}\n📌 內容：{task_content}\n⏰ 時間：{formatted_time}"
            sent_msg = await message.answer(reply_text)
            asyncio.create_task(delete_message_after_delay(sent_msg, 120))
            
        except Exception as e:
            logger.error(f"Failed to process scheduled task: {e}")
            await message.answer(f"抱歉，設定任務時發生錯誤：{e}")
            
    else:
        # Just a normal chat response
        reply_text = parsed_intent.get("reply", "我不太確定您的意思。")
        await message.answer(reply_text)

@dp.message(CommandStart())
async def command_start_handler(message: Message) -> None:
    chat_id = message.chat.id
    if await is_user_whitelisted(db_pool, chat_id):
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 管理提醒列表", callback_data="menu_list")],
            [InlineKeyboardButton(text="🗓️ 綁定 Google 行事曆", callback_data="menu_google")]
        ])
        await message.answer(
            f"你好，{message.from_user.full_name}！我是你的專屬提醒助手 V-Remind，你已經通過認證。\n"
            "你可以隨時輸入或用語音告訴我你想做什麼。",
            reply_markup=keyboard
        )
    else:
        await message.answer("請輸入配對密碼以啟用服務。")

# 處理選單按鈕的回調
@dp.callback_query(F.data == "menu_list")
async def menu_list_callback(callback: CallbackQuery):
    await show_reminders_list(callback.message.chat.id, callback.message.answer)
    await callback.answer()

@dp.callback_query(F.data == "menu_google")
async def menu_google_callback(callback: CallbackQuery):
    # 這裡直接呼叫原本的 google_login 邏輯
    await google_login_handler(callback.message)
    await callback.answer()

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
        # 確保轉為台北時間顯示
        local_time = r['trigger_time'].astimezone(tz)
        time_str = local_time.strftime("%Y-%m-%d %H:%M")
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
        
    # 確保轉為台北時間顯示
    local_time = job['trigger_time'].astimezone(tz)
    time_str = local_time.strftime("%Y-%m-%d %H:%M:%S")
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
    
    # 這裡現在會先撈出該提醒，看有沒有 google_event_id
    rem = await db_get_reminder(db_pool, rem_id, chat_id)
    if rem and rem.get('google_event_id'):
        g_config = await db_get_google_config(db_pool, chat_id)
        if g_config and g_config['token_json']:
            from bot.google_cal import delete_calendar_event
            success, new_token = await delete_calendar_event(
                g_config['token_json'], 
                g_config['calendar_id'], 
                rem['google_event_id']
            )
            if new_token != g_config['token_json']:
                async with db_pool.acquire() as conn:
                    await conn.execute('UPDATE google_configs SET token_json = $1 WHERE chat_id = $2', new_token, chat_id)

    # 1. 移除排程任務
    remove_job_from_scheduler(rem_id)
    # 2. 更新資料庫狀態為 'deleted' (驗證 chat_id)
    await db_delete_reminder(db_pool, rem_id, chat_id)
    
    await callback.answer("✅ 已成功刪除提醒！(行事曆同步已處理)")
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

    # 【同步優化】：處理延後時的 Google Calendar 同步
    new_google_event_id = None
    if old_rem.get('google_event_id'):
        g_config = await db_get_google_config(db_pool, chat_id)
        if g_config and g_config['token_json']:
            # 1. 刪除舊事件
            await delete_calendar_event(g_config['token_json'], g_config['calendar_id'], old_rem['google_event_id'])
            # 2. 建立新時間的事件
            link, event_id, new_token = await add_calendar_event(g_config['token_json'], content, new_time)
            new_google_event_id = event_id
            if new_token != g_config['token_json']:
                async with db_pool.acquire() as conn:
                    await conn.execute('UPDATE google_configs SET token_json = $1 WHERE chat_id = $2', new_token, chat_id)

    # 寫入資料庫與排程
    async with db_pool.acquire() as conn:
        await conn.execute('''
            INSERT INTO reminders (id, chat_id, content, trigger_time, status, google_event_id)
            VALUES ($1, $2, $3, $4, 'pending', $5)
        ''', new_rem_id, chat_id, content, new_time, new_google_event_id)

    await add_reminder_to_scheduler(new_time, new_rem_id, chat_id, content)

    # 移除原訊息按鈕
    try:
        await callback.message.delete()
    except Exception as e:
        logger.warning(f"Could not delete message: {e}")
        await callback.message.edit_reply_markup(reply_markup=None)

    sent_msg = await callback.message.answer(f"💤 已為您延後 {desc} 提醒：\n📌 {content}\n⏰ 新時間：{new_time.astimezone(tz).strftime('%Y-%m-%d %H:%M:%S')}")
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

# ----------------- Google Calendar Callback -----------------
async def handle_google_callback(request):
    code = request.query.get('code')
    state = request.query.get('state') # 這裡存的是 chat_id
    
    if not code or not state:
        return web.Response(text="授權失敗：缺少必要參數", status=400)
        
    chat_id = int(state)
    flow = get_google_auth_flow()
    
    try:
        # 從資料庫取出暫存的 code_verifier
        async with db_pool.acquire() as conn:
            stored_verifier = await conn.fetchval('SELECT code_verifier FROM google_configs WHERE chat_id = $1', chat_id)
        
        if not stored_verifier:
            logger.error(f"No code_verifier found in DB for chat_id: {chat_id}")
            return web.Response(text="授權失敗：找不到驗證碼，請重新發起 /google_login", status=400)

        # 【關鍵修復】：手動設定 code_verifier 確保與發起請求時一致
        flow.code_verifier = stored_verifier
        
        # 交換 Token
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: flow.fetch_token(code=code))
        creds = flow.credentials
        token_json = creds.to_json()
        
        # 建立服務並確保專屬日曆存在
        service, _ = await get_calendar_service(token_json)
        # 注意：execute() 是同步操作
        calendar_list = await loop.run_in_executor(None, lambda: service.calendarList().list().execute())
        
        # 尋找或建立 V-Remind 日曆
        final_cal_id = None
        for entry in calendar_list.get('items', []):
            if entry.get('summary') == 'V-Remind':
                final_cal_id = entry.get('id')
                break
        
        if not final_cal_id:
            new_cal = {'summary': 'V-Remind', 'timeZone': 'Asia/Taipei'}
            created_cal = await loop.run_in_executor(None, lambda: service.calendars().insert(body=new_cal).execute())
            final_cal_id = created_cal.get('id')

        # 存入資料庫
        async with db_pool.acquire() as conn:
            await conn.execute('''
                INSERT INTO google_configs (chat_id, token_json, calendar_id)
                VALUES ($1, $2, $3)
                ON CONFLICT (chat_id) DO UPDATE 
                SET token_json = EXCLUDED.token_json, calendar_id = EXCLUDED.calendar_id, updated_at = CURRENT_TIMESTAMP
            ''', chat_id, token_json, final_cal_id)
            
        # 通知使用者
        await bot.send_message(chat_id, "🎉 Google Calendar 授權成功！\n我已為您建立專屬的「V-Remind」日曆，之後的重要提醒會自動同步過去。")
        
        return web.Response(text="授權成功！您現在可以回到 Telegram 繼續使用助理了。", content_type="text/plain", charset="utf-8")
        
    except Exception as e:
        logger.error(f"Google Callback Error: {e}")
        return web.Response(text=f"授權出錯：{str(e)}", status=500)

@dp.message(Command("google_login"))
async def google_login_handler(message: Message):
    chat_id = message.chat.id
    if not await is_user_whitelisted(db_pool, chat_id):
        return
        
    try:
        flow = get_google_auth_flow()
        # 顯式傳入 state 以確保回調時能識別使用者
        auth_url, _ = flow.authorization_url(
            prompt='consent', 
            access_type='offline',
            state=str(chat_id)
        )
        
        # 將 flow.code_verifier 暫存到資料庫
        async with db_pool.acquire() as conn:
            await conn.execute('''
                INSERT INTO google_configs (chat_id, code_verifier)
                VALUES ($1, $2)
                ON CONFLICT (chat_id) DO UPDATE SET code_verifier = EXCLUDED.code_verifier
            ''', chat_id, flow.code_verifier)
        
        await message.answer(
            "🔗 請點擊下方連結登入您的 Google 帳號以啟用行事曆功能：\n\n"
            f"[點我授權 Google Calendar]({auth_url})",
            parse_mode="Markdown"
        )
    except Exception as e:
        logger.error(f"Error generating auth url: {e}")
        await message.answer("❌ 無法生成授權連結，請確認管理員已設定 Google 憑證。")
# ------------------------------------------------------------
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

    # 設定 Web Server 用於 Google OAuth Callback
    app = web.Application()
    app.router.add_get('/reminder/google/callback', handle_google_callback)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', 8080)
    await site.start()
    logger.info("Web server started on port 8080 for Google callbacks.")

    logger.info("Starting bot polling...")
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="重新啟動/查看狀態"),
            BotCommand(command="list", description="管理我的提醒列表"),
            BotCommand(command="google_login", description="綁定 Google 行事曆"),
            BotCommand(command="cancel", description="取消當前操作")
        ])
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await db_pool.close()
        await runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
