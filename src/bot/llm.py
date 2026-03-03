import os
import json
from datetime import datetime
import pytz
from openai import AsyncOpenAI

tz = pytz.timezone('Asia/Taipei')

async def parse_user_intent(user_text: str):
    base_url = os.getenv("OPENAI_BASE_URL")
    api_key = os.getenv("OPENAI_API_KEY", "dummy_key_for_litellm_if_not_needed")
    model = os.getenv("MODEL_NAME", "gpt-3.5-turbo") # default or fallback

    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url
    )

    current_time = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S %Z")
    
    system_prompt = f"""
You are a helpful assistant. The current time is {current_time}.
The user might want to set a reminder or just chat.
If the user wants to set a reminder, extract the time and the task.
Calculate the exact absolute time for the reminder based on the current time.
Respond ONLY with a valid JSON object. No markdown formatting like ```json.

Schema:
{{
  "intent": "reminder" | "chat",
  "trigger_time": "YYYY-MM-DDTHH:MM:SS+08:00", // Only if intent is reminder. Must be in ISO 8601 format with timezone.
  "task_content": "The thing to remind", // Only if intent is reminder
  "reply": "Your conversational reply to the user in Traditional Chinese (zh-TW)" // Include a confirmation or response
}}
"""

    response = await client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text}
        ],
        temperature=0.0
    )

    try:
        content = response.choices[0].message.content.strip()
        # Clean up possible markdown code blocks
        if content.startswith("```json"):
            content = content[7:-3].strip()
        elif content.startswith("```"):
            content = content[3:-3].strip()
            
        parsed_data = json.loads(content)
        return parsed_data
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Failed to parse LLM response: {content}, Error: {e}")
        return {
            "intent": "chat",
            "reply": "抱歉，我無法理解這個排程請求，或是系統發生了錯誤。"
        }

async def correct_transcription(text: str) -> str:
    """使用 LLM 來修正語音轉文字的錯字或語句不順"""
    base_url = os.getenv("OPENAI_BASE_URL")
    api_key = os.getenv("OPENAI_API_KEY", "dummy_key_for_litellm_if_not_needed")
    model = os.getenv("MODEL_NAME", "gpt-3.5-turbo")

    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url
    )

    system_prompt = """
你是一位專業的文字編輯與語音辨識校對專家。
以下是一段從語音辨識系統轉錄出來的文字，可能包含錯別字、同音異字、或是語句不通順的地方（特別是台灣常見的口語表達或中英夾雜）。

你的任務：
1. 修正明顯的錯別字與同音異字。
2. 在不改變原本意思的前提下，稍微潤飾語句使其通順。
3. 如果原文已經很完美，請直接回傳原文。
4. **請只回傳修正後的文字結果，不要加入任何解釋、引言或格式標籤。**
"""

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"需要校對的文字：\n{text}"}
            ],
            temperature=0.1 # 較低的 temperature 可以保持輸出穩定，不會過度腦補
        )
        return response.choices[0].message.content.strip()
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Failed to correct transcription: {e}")
        return text # 如果校對失敗，至少回傳原始辨識結果

