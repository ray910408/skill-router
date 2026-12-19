# MCP 接入

用 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 的 [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio) 傳輸，讓 Agent 依任務查詢同一份本機索引。預設只有三個工具。增加技能數量不會增加工具數，也不會自動縮短宿主原有的技能清單。

## 啟動

在專案根目錄安裝選配套件。以下例子使用已建立索引的 Windows 專案。請將資料庫、專案與 Agent 換成掃描時的設定。

```powershell
python -m pip install -e ".[mcp]"
python -m skill_router adapter --mcp-only --db "D:\demo\catalog.sqlite3" --project "D:\demo" --agent codex
python -m skill_router mcp --db "D:\demo\catalog.sqlite3" --project "D:\demo" --agent codex
```

第二行產生宿主設定片段，不會自動修改個人設定。第三行直接啟動服務，等待 MCP 客戶端輸入。標準輸出只傳協定訊息。通常由宿主啟動子程序，下面是可填入宿主的 `command` 和 `args` 參數範例。請使用安裝了 Skill Router 的 Python 絕對路徑。

```json
{
  "command": "D:\\tools\\router-env\\Scripts\\python.exe",
  "args": [
    "-I", "-m", "skill_router", "mcp",
    "--db", "D:\\demo\\catalog.sqlite3",
    "--project", "D:\\demo",
    "--agent", "codex"
  ]
}
```

專案、Agent、可用工具和權限在啟動時決定。每個專案使用自己的啟動設定。工具參數無法切換專案、指定本機檔案、放寬隱私或授權外部請求。

## 日常路由

| 工具 | 如何呼叫 | 回傳 |
| --- | --- | --- |
| `search_skills` | 用 `query` 搜尋，可加 `source`、`category`、`tag`、`offset` 和 `limit` | 每頁預設 5 筆，最多 10 筆。每筆含 ID、名稱、來源、內容指紋、短摘要和不可用原因 |
| `route_task` | 新任務傳 `query`，沿用 Hook 時只傳 `plan_id`，追加時傳 `previous` 與新 `query` | 依執行順序排列的技能及理由、計畫 ID、實際模式、請求數與修訂號 |
| `read_skill` | 傳入步驟的 `id` 與 `fingerprint`。建議一併提供 `plan_id` 限定計畫成員 | 核對資格與版本後，回傳該份內容和資源定位路徑。每次最多 16,000 字元 |

每次工具回覆只有一個文字區塊，內容是精簡 JSON。檢查 `isError` 後再解析回覆。

1. Hook 已提供計畫 ID 時，僅呼叫 `route_task({"plan_id":"…"})`。不得用相同任務文字猜測是否能沿用。若沒有 ID，才以 `route_task({"query":"檢查網站，只回報，跑壓測並輸出 PDF"})` 建立新計畫。
2. 依序處理 `steps`。目前步驟若已由宿主載入正確版本，避免再讀同一份內容。否則用 `read_skill` 取回該步的指令。若收到 `next_offset`，保留 ID、指紋和計畫 ID，將其值作為下次的 `offset`，讀完再使用。每次讀取都會重新驗證檔案。
3. 若任務改為「不用 PDF」，呼叫 `route_task({"previous":"…","query":"不用 PDF"})`。依新計畫繼續，舊計畫失效。已讀入的文字仍可能留在目前對話。

工具只套用 Agent 自動呼叫資格。手動限定的技能可在搜尋中看到限制，仍應透過宿主允許的手動方式使用。技能內容沒有權限授予管理操作。

## 管理與回復

只有啟動命令明確加上 `--admin`，才會提供以下三個工具。僅供需要管理權的受信任客戶端使用。請在宿主中保留寫入確認機制。服務能檢查批次代號與確認欄位，無法從布林值判定操作人身分。

| 工具 | 使用方式 |
| --- | --- |
| `inspect_skills` | `view` 可選 `catalog`、`pending`、`settings`、`benchmark` 或 `operation`。前兩者接受搜尋分頁參數，查批次時應帶 `operation` |
| `preview_changes` | 傳入最新 `revision` 與 1 到 20 筆 `changes`，或最新 `revision` 與一個 `undo` 批次代號。回傳前後差異及新 `operation` |
| `apply_changes` | 使用者已確認這次預覽後，傳入同一個 MCP 程序發出的 `operation` 和 `confirm: true`。每個代號只能在這裡送出一次 |

可用的變更包括接受分類 `accept`、略過 `skip`、人工修改 `edit`，以及變更本專案的同名選擇策略 `config`。例如以 `inspect_skills` 回覆中的修訂號和技能 ID 組成一次預覽。

```json
{
  "revision": {"catalog": 1, "review": 0, "settings": 1},
  "changes": [
    {"action": "edit", "id": "example_id", "category": "Development/Testing", "add": ["report"]},
    {"action": "config", "values": {"strategy": "native"}}
  ]
}
```

- 策略可選 `native`、`quality`、`order`。設為 `null` 可清除專案覆寫。管理工具無法修改來源、全域設定、路由模式、模型或隱私。
- 只保留此程序最近 128 筆尚未送出的預覽資格。其他程序或入口建立的預覽不能直接套用。已套用的同專案批次可從其他入口發起回復，前提是全部變更的前後值都在允許範圍內。
- 套用回覆中斷時，先以 `inspect_skills` 的 `operation` 檢查 `applied` 和 `result`。避免直接重送。若尚未完成，讀取目前修訂和差異，再重新預覽。
- `conflict` 表示原有版本或狀態無法沿用。請先核對檔案、資格或最新修訂。`forbidden` 表示權限或操作範圍不符，`invalid_request` 表示參數不合法，`unavailable` 表示服務失敗。錯誤不回傳原始例外文字。

## 隔離測試

```console
python -m pip install -e ".[dev,mcp]"
python -m pytest -q tests/test_mcp_server.py
```

測試使用虛構技能和暫存資料庫。先將模擬提交事件交給 Hook 的 CLI 子程序，再經官方 SDK 客戶端連到 MCP 的 CLI 子程序，驗證計畫沿用、追加需求、版本檢查及跨回合讀取。管理權限、修訂衝突和回復另用 SDK 記憶體傳輸測試。這些驗證無法證明某個宿主一定會主動選用 MCP。
