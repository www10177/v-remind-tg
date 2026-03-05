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

    now = datetime.now(tz)
    # 使用明確的 ISO 格式含時區偏移，避免 CST 歧義
    current_time_str = now.strftime("%Y-%m-%d %H:%M:%S %z")
    weekday_str = now.strftime("%A") # 取得星期幾
    
    system_prompt = f"""
你是一位專業的智慧助手。
當前時間資訊：
- 完整時間: {current_time_str}
- 年份: {now.year}
- 月份: {now.month}
- 日期: {now.day}
- 星期: {weekday_str}

任務指引：
1. 判斷使用者意圖與目標時間：
   - 「設定提醒 (reminder)」：目標時間距離現在 **24 小時以內** 的任務。例如：十分鐘後、一小時後、今天晚上、明天早上（若現在是早上）。
   - 「行事曆事件 (calendar)」：目標時間距離現在 **超過 24 小時**，或指定了 **未來的具體日期**（如：下週三、3月6日、明年）。
   - 「一般閒聊 (chat)」：不含具體時間指令。
   - **注意**：請忽略使用者使用的動詞（例如「提醒我」、「幫我約」、「記下來」），請單純依據「時間距離」來決定意圖。
2. 精確計算目標時間。注意相對時間詞彙：
   - 「明年」指 {now.year + 1} 年。
   - 「下個月」需根據當前月份正確進位。
   - 若使用者說的日期（如 3月6日）在當前日期之前，且未指定年份，應視為明年的該日期。
3. **必須先在 `thinking` 欄位寫下你的推理過程**，包含：當前時間、目標時間計算、以及為何選擇該意圖（是否超過 24 小時）。
4. 回覆請一律使用繁體中文 (zh-TW)。

回應格式 (JSON ONLY):
{{
  "thinking": "步驟化推理過程...",
  "intent": "reminder" | "calendar" | "chat",
  "trigger_time": "YYYY-MM-DDTHH:MM:SS+08:00", // ISO 8601 格式
  "task_content": "提醒內容或事件名稱",
  "reply": "給使用者的中文回覆訊息"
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

