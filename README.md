# Skill Router

跨 Agent 的本機 Skills 分類與路由。目標是在保留手動指定技能與來源限制的前提下，減少每個任務讀入的無關指令。

## 開始使用

```console
python -m pip install -e .
skill-router scan
skill-router search benchmark
skill-router route "壓測" --simulate
skill-router review list --source codex --json
```

預設掃描使用者與目前工作目錄的技能，索引保存在本機。若只想試用虛構技能，請先看[隔離範例、來源與批次審核](doc/catalog.md)。執行掃描不會改寫任何技能，讀取問題會顯示在 `diagnostics`。

一次決定不載入、直接載入或分階段載入。詳見[版本策略、按需讀取與補選](doc/routing.md)。

## Local Web Dashboard

安裝 `python -m pip install -e ".[dashboard]"` 後執行 `skill-router dashboard --port 0`。打開終端機印出的一次性本機網址。可搜尋技能、預覽與回復批次分類、模擬路由、管理設定和閱讀基準報告。詳見[操作說明](doc/dashboard.md)。

## 本機語意搜尋

安裝 `python -m pip install -e ".[semantic]"` 後，依[模型安裝與驗證](doc/models.md)準備本機權重。支援 multilingual MiniLM、E5-small、自訂 ONNX 與已確認關閉雲端的本機 Ollama。未安裝模型時仍可使用關鍵字與別名。

## 接入 Agent

安裝 `python -m pip install -e ".[mcp]"`。在已建立索引的專案執行 `skill-router adapter --agent codex`、`--agent claude` 或 `--agent cursor` 取得該專案的設定片段。只輸出建議，不修改你的設定。詳見 [Hook 與宿主設定](doc/hooks.md)、[MCP 操作與權限](doc/mcp.md)。

## 隔離檢查

使用 Python 3.13 或更新版本，從專案根目錄執行。

```console
python -m skill_router probe --agent cursor
python -m skill_router probe
```

結果中的 `true` 和 `false` 代表實際觀察，`null` 表示無法確認。成功執行檢查不保證宿主支援所有功能。探測器使用暫存資料夾，不註冊到個人設定，不需要模型金鑰。請只在信任的本機 CLI 環境執行。

Cursor Desktop 只讀取版本與 CLI 說明，檢查隔離目錄下兩個同名技能的佈局。若 CLI 提供 MCP 註冊選項，先採按需 MCP。此檢查無法證明實際提交、技能載入或模型會聽從提示。

Claude Code 檢查使用真實 CLI、暫存的使用者與專案設定、第三個 `--add-dir` 來源，以及只回傳固定訊息的本機 Messages 端點。以送到模型前的標記確認技能正文及 Hook，不測模型自行決策。可用 `python -m skill_router probe --agent claude` 單獨執行。

Codex 檢查以 `app-server` 取得原生清單並送出四個獨立回合。只在暫存的 `CODEX_HOME` 信任精確比對過的測試 Hook，模型端點為本機 Responses 模擬器。執行 `python -m skill_router probe --agent codex` 可重現。

### P0 實測紀錄

| Windows 宿主 | 清單、提交與提示 | 手動指定與同名版本 | 還原 |
| --- | --- | --- | --- |
| Codex CLI 0.177.3 | 同名兩版都在清單，四次提交均收到 Hook 提示 | `$唯一名稱` 載入正文，`$同名` 未載入任一版。結構化 skill 輸入加路徑可分別選到專案與個人版 | 暫存檔已清除 |
| Cursor Desktop 2.6.19 | CLI 提供 `--add-mcp`，對話未驗證 | 未驗證 | 暫存檔已清除 |
| Claude Code 2.1.332 | 一般提交含個人與額外來源的描述、Hook 提示，不含正文 | `/sr-p0-twin` 載入個人版，`/extra:sr-p0-twin` 載入額外來源版，專案同名版未出現 | 暫存檔已清除 |

## 開發檢查

```console
python -m pip install -e ".[dev,dashboard,mcp,semantic]"
python -m pytest -m "not host"
ruff check .
ruff format --check .
```

設定環境變數 `SKILL_ROUTER_HOST_TESTS=1` 後執行 `python -m pytest -m host`，可額外驗證已安裝的宿主。沒有安裝的端會跳過。

本機資料庫、個人規劃筆記、模型與原始報告不納入版本控制。請勿上傳個人技能內容或憑證。
