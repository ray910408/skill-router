# Hook 與宿主設定

先在可信任的環境安裝 `python -m pip install -e ".[mcp]"`，以同一個環境掃描專案並產生設定。輸出的命令固定使用目前的 Python 絕對路徑與隔離模式 `-I`，因此不能只從未安裝的原始碼目錄執行。使用可常駐的虛擬環境，不要指向短期測試目錄。

```console
skill-router adapter --agent codex
skill-router adapter --agent claude
skill-router adapter --agent cursor
```

- Codex 輸出 `mcp` 內的 TOML 文字與 `hook` 內的 hooks.json 物件。Claude Code 輸出 MCP JSON 與 settings.json 的 hooks 欄位。Cursor 僅產生 mcp.json 的按需設定。可用 `--mcp-only` 強制其他端也只產生 MCP 設定。
- 合併前先備份目標檔，保留原有伺服器與 Hook。命令輸出是 JSON，TOML 要取解碼後的字串。根據宿主的專案範圍逐一合併，僅啟用你認得的命令。不要替其他專案全域註冊此設定。Codex 可能需要從宿主介面另外信任 Hook。
- MCP 預設只有三個查詢與讀取工具。額外的 `--admin` 限於受信任的管理工作階段。設定片段以目前專案、Agent、資料庫及 `--tool` 綁定，切換專案時須更新。此處的 Hook 與 MCP 只使用本機路由。
- 停用時移除新增的 `skill_router` MCP 項目和對應的 `UserPromptSubmit` 命令，或在確認備份後未發生其他變更時還原備份，再重開對話。移除接入不會刪除本機索引。

## 如何驗證

使用新對話，觀察日誌或宿主工具紀錄。Hook 先確認工作目錄與事件類型，建議需要技能時才附加 `route_task` 和一次決策的代號。該步不傳送正文、技能描述與原始查詢。MCP 檢查版本與範圍後沿用結果，到當前步驟才用 `read_skill` 取回內容。計畫會在 24 小時後失效。

如果宿主沒有傳回代號，不能根據文字認定是同一次任務。請在需要時手動查詢 MCP。Hook 預設給路由子程序 2.5 秒，宿主設定片段的時限為 4 秒。事件不符、未建索引、逾時與發生錯誤均不阻止提交；內部模型超時可先改用關鍵字。Hook 不會自動重送外部請求。

`SKILL_ROUTER_HOST_TESTS=1` 搭配 `python -m pytest tests/test_hooks.py -m host` 會在暫存環境執行實際 Codex、Claude Code CLI，將原生提示送到本機模擬端點。此測試在暫存的測試腳本內引入原始碼，另以 SDK stdio 測試確認 MCP 交接。未驗證特定桌面版本的生產設定、Cursor 對話與真實模型的自主選擇。
