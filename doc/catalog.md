# 掃描與審核

Python 3.13。安裝後可用 `skill-router` 取代 `python -m skill_router`。各入口共用同一個本機 SQLite 路徑。預設存到 `~/.skill-router/catalog.sqlite3`，可設定 `SKILL_ROUTER_DB` 或逐次指定 `--db`。請使用自己的非共享資料夾，資料庫包含路徑、名稱和描述。CLI 預設輸出 UTF-8 JSON。

## 只掃描自己的測試目錄

以下為 PowerShell 範例。從專案根目錄執行，先建立虛構測資和一份設定。範例資料庫與規劃文件分開，請使用新的測試目錄。

```powershell
$env:SKILL_ROUTER_DB = "$PWD\.local\demo.sqlite3"
$root = "$PWD\.local\demo"
New-Item -ItemType Directory -Path "$root\benchmark" -Force | Out-Null
@'
---
name: benchmark
description: Measure performance
---
Compare the two timings.
'@ | Set-Content "$root\benchmark\SKILL.md" -Encoding utf8
@{
  sources = @(@{key='custom:demo';root=$root;compatible=@('codex','claude')})
  policies = @{'custom:demo'='manual'}
} | ConvertTo-Json -Depth 6 | Set-Content .local\settings.json -Encoding utf8
python -m skill_router config --set '@.local/settings.json'
```

先核對預覽，將輸出的 `operation` 代入下面的 `OP`。每個寫入批次只有一次效果。回應遺失先用 `review inspect OP`。

```console
python -m skill_router review apply OP
python -m skill_router scan --only-custom
python -m skill_router review list --source custom:demo --json
python -m skill_router review accept ID
python -m skill_router review apply ACCEPT_OP
python -m skill_router search 壓測
```

`review edit ID --set-category Development/Testing --add browser --remove api` 可人工調整。多筆可傳多個 ID。也可以用 `review skip ID` 或以 `review preview @batch.json` 傳入不同動作的 JSON 陣列。每一種都要檢查預覽後再執行 `review apply OP`。要反向套用則執行 `review undo OP` 再核對並套用新的操作代號。若同欄位已變或索引有新修訂，請刷新後重做預覽。

## 真實來源與範圍

- `scan` 掃描目前專案與個人的 Codex、Claude Code、Cursor、共用 .agents 及已設定的自訂來源。每次取代**該專案**的完整快照，未出現或讀取失敗的技能不再可選。檢查輸出中的 `diagnostics`。人工紀錄獨立保留。
- `scan --native-codex` 額外啟動目前安裝的 Codex app-server，以其 skills/list 取代該專案的 Codex 目錄判斷，包含實際提供的 plugin。這會使用現有 Codex 環境，僅在信任的專案內執行。清單請求失敗時不發布新快照。普通掃描不讀 plugin cache。
- `scan --rebuild` 強制重建該專案的索引列。`scan --reevaluate` 依目前策略重評現有建議。更換來源政策一般只影響後續更新。完全自動採最佳規則，人工模式每次待確認，smart 僅對無衝突的已知名稱自動分類。尚無統計校準時，相似度不作為自動核准依據。
- 自訂來源須以 `custom:` 開頭並指定絕對路徑。未列出相容 Agent 時僅供查找。來源變更後重新掃描。查詢可帶 `--agent`、`--project` 和可重複的 `--tool`。可用條件與搜尋可見性分開。
- `config --scope global` 設定全域值，省略時設定專案值。加 `--name` 指定技能的版本策略。設定值用 JSON 的 null 取消覆寫。列表與字典以整個欄位覆寫，先檢查 `config` 的 values 和 origins。設定不會修改宿主檔案。
