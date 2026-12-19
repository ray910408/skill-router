# 選擇、讀取與補選

先依[本機目錄教學](catalog.md)建立索引。指定相同的 `--db`、`--project`、`--agent` 與 `--tool`；預設為本機資料庫、目前工作目錄、Codex、沒有額外工具。路由只給讀取計畫，不執行技能或其附屬腳本。

```console
skill-router route "檢查網站，只回報問題，跑壓測並輸出 PDF" --model off
skill-router route --plan-id PLAN
skill-router read ID FINGERPRINT --plan-id PLAN
skill-router route "不用 PDF，改成簡報" --previous PLAN
skill-router route "壓測" --model minilm --timeout 20 --simulate
```

- 第一次會回傳 `kind`、`steps`、`plan_id`、召回候選與排除原因。沒安裝合適技能時可為空。沿用時只送計畫代號，未保留完整候選與排除清單。重複文字一律視為不同的任務。模擬不建立可沿用的計畫。
- 每步開始時才以步驟內的 `id` 及 `fingerprint` 讀取。回傳原文與原始位置，使用該目錄解析相對資源。版本、相依工具、呼叫資格或設定不符就停止。請把第三方文字視為未受信任的輸入。
- `--previous` 用來追加需求或取消未讀步驟，會取代舊計畫。代號有效 24 小時。計畫不保存任務原文，會綁定專案、Agent、工具及資料修訂。設定或索引更新會保守地使現有計畫失效。
- 手動指定可先 `search`，再 `route "任務" --explicit ID`。只有手動允許的版本會被選用。手動讀取使用 `read ID FINGERPRINT --manual`。指定的版本不可用時不另換版本。
- 如需優先使用某個來源，以 `config --set @order.json` 預覽，例如檔案內容為 `{"strategy":"order","order":["custom:demo","codex"]}`。全域、個別與專案的設定由低到高依序為全域預設、全域個別、專案預設、專案個別。個別可指定 `{"pin":"ID"}`，明示的單次選擇最優先。以 `review apply OP` 套用。
- `feedback ID FINGERPRINT success` 或 `failure` 由使用者提供已確認的成果。依品質選版時，同 Agent、版本指紋、技能與分類至少各有三筆回饋才比較成功比例，缺資料或同分時以原生順序處理。載入本身不會新增成功紀錄。

## 何時會退回關鍵字

名稱、雙語提示詞、使用者別名與拒選條件先產生候選。SQLite FTS5 和向量檢索在可用版本內各自排序，再以 reciprocal rank fusion 合併。符合多個不重疊提示詞時按原文順序產生步驟。否定、衝突、只讀和一般解釋有獨立規則，複雜語句仍可能誤判，請先檢查計畫。分類與提示詞是有限詞表，新領域可用 `{"aliases":{"skill-name":["常用短詞"]}}` 補充。

模型缺失或逾時會在 `semantic.fallback` 顯示。自訂 ONNX 與 Ollama 預設只參與排名，需要明確設定 `thresholds` 才會單靠相似度決定載入，例如 `{"thresholds":{"onnx":0.65}}`。這是格式範例，須依自己的語料調校。內建模型門檻也是保守起始值，不是準確率。
