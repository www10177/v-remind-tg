import os
import logging
import asyncio
from openai import AsyncOpenAI
from faster_whisper import WhisperModel
from bot.llm import correct_transcription

logger = logging.getLogger(__name__)

# 延遲初始化模型，避免啟動時佔用不必要的資源
_local_model = None

def get_local_model():
    global _local_model
    if _local_model is None:
        model_size = os.getenv("WHISPER_MODEL_SIZE", "base")
        logger.info(f"Loading local Whisper model: {model_size}")
        # 在 CPU 上運行，使用 int8 可以大幅減少記憶體佔用與加速
        _local_model = WhisperModel(model_size, device="cpu", compute_type="int8")
    return _local_model

async def transcribe_audio_api(audio_path: str) -> str:
    """使用外部 API (LiteLLM/OpenAI) 進行語音辨識"""
    base_url = os.getenv("OPENAI_BASE_URL")
    api_key = os.getenv("OPENAI_API_KEY", "dummy_key")
    model_name = os.getenv("STT_MODEL_NAME", "whisper-1")
    
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    
    with open(audio_path, "rb") as audio_file:
        response = await client.audio.transcriptions.create(
            model=model_name,
            file=audio_file
        )
    return response.text

def transcribe_audio_local(audio_path: str) -> str:
    """使用本地 Faster-Whisper 進行語音辨識"""
    model = get_local_model()
    # 鎖定語言為中文 ('zh')，並加入 initial_prompt 強制引導模型輸出「繁體中文（台灣習慣用語）」
    # 這是 Whisper 模型非常有用的 Prompt Engineering 技巧，能大幅減少簡體字與大陸用語
    prompt = "這是一段繁體中文的台灣口音語音，請用繁體中文輸出。"
    segments, info = model.transcribe(audio_path, beam_size=5, language="zh", initial_prompt=prompt)
    text = "".join([segment.text for segment in segments])
    return text.strip()

async def process_audio(audio_path: str) -> str:
    """
    處理語音檔案的入口函數。
    根據 STT_MODE 設定，決定是本地端優先還是 API 優先。
    支援模式：'auto' (本地失敗跳 API), 'local' (純本地), 'api' (純 API)
    """
    mode = os.getenv("STT_MODE", "auto").lower()
    text = ""
    
    if mode in ["local", "auto"]:
        try:
            logger.info("Attempting local transcription...")
            # 本地推論是 CPU 密集且同步的操作，必須丟到 background executor 避免阻塞 asyncio
            loop = asyncio.get_running_loop()
            text = await loop.run_in_executor(None, transcribe_audio_local, audio_path)
        except Exception as e:
            logger.error(f"Local transcription failed: {e}")
            if mode == "local":
                raise e
                
    if not text and mode in ["api", "auto"]:
        try:
            logger.info("Attempting API transcription...")
            text = await transcribe_audio_api(audio_path)
        except Exception as e:
            logger.error(f"API transcription failed: {e}")
            raise e
            
    # 如果有成功辨識出文字，且設定了要使用 LLM 進行校對
    if text and os.getenv("STT_LLM_CORRECTION", "false").lower() == "true":
        logger.info(f"Original transcription: {text}")
        logger.info("Sending to LLM for correction...")
        text = await correct_transcription(text)
        logger.info(f"Corrected transcription: {text}")

    return text
