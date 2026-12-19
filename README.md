# Skill Router

跨 Agent 的本機 Skills 分類與路由。目標是在保留手動指定技能與來源限制的前提下，減少每個任務讀入的無關指令。

## 隔離檢查

使用 Python 3.13 或更新版本，從專案根目錄執行。

```console
python -m skill_router probe --agent cursor
python -m skill_router probe
```

結果中的 `true` 和 `false` 代表實際觀察，`null` 表示無法確認。成功執行檢查不保證宿主支援所有功能。探測器使用暫存資料夾，不註冊到個人設定，不需要模型金鑰。請只在信任的本機 CLI 環境執行。

Cursor Desktop 只讀取版本與 CLI 說明，檢查隔離目錄下兩個同名技能的佈局。若 CLI 提供 MCP 註冊選項，先採按需 MCP。此檢查無法證明實際提交、技能載入或模型會聽從提示。

## 開發檢查

```console
python -m pip install -e ".[dev]"
python -m pytest -m "not host"
ruff check .
ruff format --check .
```

本機資料庫、個人規劃筆記、模型與原始報告不納入版本控制。請勿上傳個人技能內容或憑證。
