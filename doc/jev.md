# Jev 路由與資料範圍

`skill_router.jev.decide` 接受一則任務、已依權限與相容性篩選的候選清單，以及隱私模式。呼叫端須先取得外部推論授權，並在本機檢查使用者點名、排除條件和版本政策。使用 `local` 時直接走本機路由，無須安裝 SDK 或設定金鑰。

## 安裝與驗證

本機選配 [TypeSafe Python SDK](https://docs.typesafe.ai/sdk/python)。對外推論使用環境變數 `TYPESAFE_API_KEY`，只在需要實際呼叫時讀取。請勿把金鑰寫進設定、指令歷程或報告。

```console
python -m pip install -e ".[dev,jev]"
python -m pytest -q tests/test_jev.py
```

測試使用虛構資料和本機回放。已安裝 SDK 時，另由 `httpx2.MockTransport` 攔截官方 SDK 序列化後的請求，檢查欄位、重導、逾時、錯誤與重送次數。沒有 SDK 時只略過這組傳輸測試。測試不需要真實金鑰。線上準確率、延遲和帳單仍需另行驗證。

## 送出哪些資料

所有候選在單次決策中都以 `s0`、`s1` 等位置代號表示。原始 ID、路徑、來源紀錄、其他輪次對話和未列出的欄位都不會主動附上。程式不自行開啟技能檔或專案檔案。

| 模式 | 任務 | 每個候選 |
| --- | --- | --- |
| `minimal` | 由本機詞表產生的主題、順序、否定與意圖 | 固定詞表中的標籤。無可用標籤的候選不參與該次外部選擇 |
| `redacted` | 過濾敏感欄位的當次指令 | 過濾後的名稱與描述，分別最多 128 和 700 字元 |
| `full` | 與 `redacted` 相同的指令保護 | 加上呼叫端明確提供的必要片段，過濾後最多 512 字元 |

例如「先檢查網站，只回報，再壓測，不用 PDF」在 `minimal` 下只傳 QA、效能測試、排除 PDF 和唯讀意圖。若無法產生摘要、所有候選都缺少允許的標籤，或遇到難以區分範圍的私鑰區塊，會以 `privacy_blocked` 停止外部判斷。所有批次都先在本機完成這項檢查。

文字過濾涵蓋常見金鑰、密碼、連線字串、私人路徑、網址、電子郵件、IP 與長數字。偵測到憑證標記時會捨棄該欄位後續文字，可能一併遺失任務細節。規則無法辨識所有人名、專案代號、任意格式的祕密或語意限制。凡是不得外傳的任務，請使用 `local`。

## 一次決策與多個請求

模型固定為 [`jev-1.16.0`](https://docs.typesafe.ai/models)。將任務放進共用的 `state`，用多個獨立 [Noul](https://docs.typesafe.ai/primitives/noul) 問題決定是否需要技能、是否分階段以及各候選是否合適。每個技能只放在自己的問題內。

- 先用 `needs ≥ 0.60` 決定是否繼續。未達門檻時停止後續批次。
- 每個 `sN ≥ 0.70` 的候選按輸入順序入選。可同時選用多個，也可全部不選。
- 選到兩個以上且 `staged ≥ 0.60` 時建議分階段。執行順序由呼叫端預排。

上述門檻是待校準的起始值。單次任務上限 8,192 UTF-8 bytes。每批最多 96 個技能，按序列化大小保守控制於約 48,000 bytes。這是本機估算，實際限制依 [模型上下文](https://docs.typesafe.ai/models#context-length) 與 [服務請求規則](https://docs.typesafe.ai/api/errors) 而定。後續批次會再次送出相同的已過濾任務，各候選只問一次。

固定使用 `https://api.typesafe.ai/v1/systemone`，停用 SDK 自動重試、環境代理與 HTTP 重新導向。所有批次共用逾時預算，每次套用剩餘時間作為 HTTP 操作逾時，回覆超時就棄用。網路層可能晚於預算返回，逾時的請求仍可能計費。任一批失敗即停止，捨棄已收集的選擇，不重送，不放寬隱私設定。

## 結果與錯誤

| 欄位 | 說明 |
| --- | --- |
| `selected`、`staged` | 本機 ID 和分階段建議。空清單且 `error` 為空表示未選用技能 |
| `requests` | 已開始的呼叫次數，含失敗或逾時。回放時為模擬呼叫次數 |
| `model`、`input_tokens`、`output_tokens` | 指定模型和已收到的 SDK 用量。缺少證據時 token 數為空 |
| `cost` | SDK 回覆未附實付金額，保留空值 |
| `error` | 僅回傳錯誤代號，省略原始請求、服務回應與例外文字 |

`invalid_input` 和 `privacy_blocked` 代表送出前檢查失敗。`missing_key`、`invalid_key` 和 `missing_sdk` 表示連線設定問題。其餘錯誤包含 `timeout`、`rate_limited`、`invalid_response` 與 `unavailable`。改用本機結果時應保留這些代號，Benchmark 分開列出降級與真實外部結果。

### 離線回放範例

傳入 `client` 即使用自訂函式，略過 SDK 和金鑰。下例只檢查分流邏輯。

```python
from skill_router.jev import decide


def replay(*, state, questions, model, timeout):
    expected = {"needs": 0.95, "staged": 0.1, "s0": 0.9}
    return {key: expected[key] for key in questions}


row = {"id": "doc-1", "name": "pdf", "description": "Export PDF", "tags": ["pdf"]}
decision = decide("匯出 PDF", [row], "minimal", client=replay)
assert decision["selected"] == ["doc-1"]
assert decision["requests"] == 1 and decision["error"] is None
```
