# Lessons Learned: V-Remind TG 開發故障紀錄與優化筆記

這份文件記錄了開發過程中所遇到的重大 Bug、安全疏忽及其解決方案，旨在作為未來維護或新功能開發的警戒與參考。

## 1. 安全性：敏感資訊外洩 (Secret Leakage)
*   **問題點**：
    *   初期 `.gitignore` 語法錯誤（誤用轉義字元），導致 `.env` 被正式 Commit 進 Git 歷史。
    *   隨後忽略了編輯器產生的 `.env.swp` (Swap file)，導致金鑰再次被追蹤。
*   **解決方案**：
    *   徹底刪除 `.git` 資料夾並重置歷史紀錄。
    *   導入極其嚴謹的 `.gitignore` 模板，包含所有常見的暫存檔、快取與環境變數檔案。
*   **教訓**：在進行 `git add .` 之前，務必再次檢查 `git status`；對於包含 `.env` 的專案，應在初始化之初就封鎖所有隱藏檔案與暫存格式。

## 2. 非同步機制：Coroutine Never Awaited
*   **問題點**：
    *   在 `AsyncIOScheduler` 中設定了 `ThreadPoolExecutor` 來執行任務。
    *   由於提醒函數是 `async def`，排程器在線程池中呼叫它時僅拿到 Coroutine 物件卻未 `await`，導致提醒完全沒有送出。
*   **解決方案**：
    *   移除 `ThreadPoolExecutor`，讓 `AsyncIOScheduler` 直接在主事件迴圈（Event Loop）中執行非同步任務。
*   **教訓**：非同步框架（如 `aiogram`）與第三方排程器整合時，執行緒模型（Threading vs Asyncio）必須保持一致。

## 3. 資料可靠性：Misfire 導致任務遺失
*   **問題點**：
    *   APScheduler 預設的 `misfire_grace_time` 只有 1 秒。
    *   當 Bot 停機維護時，原本預定觸發的提醒一旦過期，重啟後會被排程器判定為「失效」並直接從資料庫刪除。
*   **解決方案**：
    *   設定 `misfire_grace_time: None`。
*   **教訓**：「資料可以晚送，但絕對不能不送」。對於提醒系統，必須強制要求系統補發所有在停機期間錯過的任務。

## 4. 時區偏差 (Timezone Inconsistency)
*   **問題點**：
    *   PostgreSQL 儲存的是 UTC 時間，直接讀取顯示會導致 8 小時的落差。
    *   LLM 提示詞中使用 `CST` 縮寫具有歧義（可能被誤認為美國中部時間），導致日期計算錯誤。
*   **解決方案**：
    *   在所有使用者介面層級強制使用 `.astimezone(tz)` 轉換。
    *   LLM 提示詞改用明確的偏移量格式 `+08:00` 並提供拆解後的年、月、日、星期。
*   **教訓**：涉及時間的跨平台系統，必須在儲存層（UTC）與呈現層（Local）之間建立明確且一致的轉換邊界。

## 5. OAuth2 PKCE 驗證失敗
*   **問題點**：
    *   Google OAuth2 預設開啟 PKCE 防護，要求發起請求與交換 Token 時使用相同的 `code_verifier`。
    *   由於 Web Server 是在不同 Request 中處理 Callback，Flow 物件重啟導致金鑰丟失，引發 `invalid_grant` 錯誤。
*   **解決方案**：
    *   將 `code_verifier` 持久化存入資料庫，並在 Callback 時手動回填至 Flow 物件。
*   **教訓**：無狀態（Stateless）的 Web 處理流程在處理有狀態（Stateful）的 OAuth 流程時，必須透過外部儲存（DB/Session）來橋接關鍵驗證資訊。

## 6. 資料庫結構同步
*   **問題點**：
    *   `CREATE TABLE IF NOT EXISTS` 僅在表不存在時生效，無法處理後續程式碼更新帶來的「欄位變動」。
*   **解決方案**：
    *   手動執行 `ALTER TABLE` 補齊缺失欄位。
*   **教訓**：開發中後期若有 Schema 異動，應撰寫 Migration 腳本或直接執行修改命令，不可僅依賴程式碼中的 `CREATE` 語句。
