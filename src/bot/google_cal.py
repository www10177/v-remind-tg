import os
import json
import logging
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from google.auth.transport.requests import Request

logger = logging.getLogger(__name__)

# Google Calendar 權限範圍：讀寫日曆設定與事件
SCOPES = ['https://www.googleapis.com/auth/calendar']

def get_google_auth_flow(chat_id: int = None):
    """建立 OAuth2 Flow 物件"""
    client_config = {
        "web": {
            "client_id": os.getenv("GOOGLE_CLIENT_ID"),
            "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [os.getenv("GOOGLE_REDIRECT_URI")]
        }
    }
    
    flow = Flow.from_client_config(
        client_config,
        scopes=SCOPES
    )
    flow.redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")
    return flow

async def get_calendar_service(token_json):
    """根據存儲的 token 建立 Google Calendar Service"""
    creds = Credentials.from_authorized_user_info(json.loads(token_json), SCOPES)
    
    # 如果過期則刷新
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        # 注意：刷新後的 token 應該要回寫資料庫，這部分會在調用處處理
        
    return build('calendar', 'v3', credentials=creds), creds

async def ensure_vremind_calendar(service):
    """確保使用者帳號中有 V-Remind 專屬日曆，若無則建立"""
    calendar_list = service.calendarList().list().execute()
    
    for entry in calendar_list.get('items', []):
        if entry.get('summary') == 'V-Remind':
            return entry.get('id')
            
    # 沒找到，建立一個新的
    new_calendar = {
        'summary': 'V-Remind',
        'timeZone': 'Asia/Taipei',
        'description': 'V-Remind TG 智慧助理專用日曆'
    }
    created_calendar = service.calendars().insert(body=new_calendar).execute()
    return created_calendar.get('id')

import asyncio

async def add_calendar_event(token_json, summary, start_time, end_time=None):
    """在專屬日曆中新增事件"""
    service, creds = await get_calendar_service(token_json)
    
    # 這裡假設已經有存儲的 calendar_id，實務上調用時會傳入
    # 如果為了簡化，可以在這裡動態找一次
    calendar_id = await ensure_vremind_calendar(service)
    
    import pytz
    tz = pytz.timezone('Asia/Taipei')
    
    # 確保時間帶有正確的台北時區偏移量
    local_start = start_time.astimezone(tz)
    
    if not end_time:
        from datetime import timedelta
        end_time = local_start + timedelta(minutes=30)
    
    local_end = end_time.astimezone(tz)

    event = {
        'summary': summary,
        'start': {
            'dateTime': local_start.isoformat(),
            'timeZone': 'Asia/Taipei',
        },
        'end': {
            'dateTime': local_end.isoformat(),
            'timeZone': 'Asia/Taipei',
        },
    }

    loop = asyncio.get_running_loop()
    event_result = await loop.run_in_executor(None, lambda: service.events().insert(calendarId=calendar_id, body=event).execute())
    return event_result.get('htmlLink'), event_result.get('id'), creds.to_json()

async def delete_calendar_event(token_json, calendar_id, event_id):
    """從日曆中刪除事件"""
    service, creds = await get_calendar_service(token_json)
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: service.events().delete(calendarId=calendar_id, eventId=event_id).execute())
        return True, creds.to_json()
    except Exception as e:
        logger.error(f"Failed to delete google event: {e}")
        return False, creds.to_json()
