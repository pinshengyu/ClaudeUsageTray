Claude Usage Tray 1.0 (Windows 10/11)

資料來源：Claude Code 的 OAuth 憑證（%USERPROFILE%\.claude\.credentials.json），
查詢 https://api.anthropic.com/api/oauth/usage（與 Claude Code /usage 同一來源）。
只讀取額度，不會發送模型請求，也不會消耗額度；token 只放在 HTTP 標頭，不另存。
注意：這是未公開的內部端點，Anthropic 可能隨時更改；額度在 claude.ai、Claude Code 之間共用。

需求：Claude 訂閱方案（Pro / Max / Team 等），並已在 Claude Code 以該帳號登入。
      API 金鑰（Console 按量計費）沒有 5 小時／每週額度，不適用。

安裝：
1. 確認 claude --version 可執行，且曾執行 claude 並登入。
2. 解壓縮本資料夾到固定位置（例如桌面 ClaudeUsageTray）。
3. 在資料夾開啟 PowerShell，執行：powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
4. 雙擊 start.vbs；如系統匣圖示被隱藏，請展開右下角 ^。
5. 單擊圖示彈出或隱藏小視窗。右鍵可立即更新或結束。滑鼠停在圖示上可看 5 小時剩餘 %。
6. 開機啟動（選用）：powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\enable_startup.ps1
   取消：powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\disable_startup.ps1

顯示內容：5 小時額度、每週額度（全部模型）、各模型每週額度（如 Opus / Sonnet / Fable，依方案）、額外用量。

若無法讀取：
- 「登入已過期」：OAuth token 約數小時過期，開啟 Claude Code 隨便執行一次即會自動更新。
- 「429」：查詢過於頻繁。預設每 3 分鐘更新一次，手動更新至少間隔 30 秒，遇 429 會依 Retry-After 自動延後（沒有則指數退避，最長 30 分鐘）。
  注意：token 過期時此端點也會回 429（不是 401）。程式會在 token 過期前自動執行 claude auth status 讓 Claude Code 換新 token（不消耗額度）。
- 若使用 CLAUDE_CONFIG_DIR 環境變數，程式會改讀該資料夾的 .credentials.json。
- 測試錯誤訊息可在 PowerShell 使用 .\.venv\Scripts\python.exe .\claude_usage_tray.py

注意：這是 Python 原始程式套件，不是預先編譯的獨立 exe。
