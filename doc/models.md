# 離線向量搜尋

預設選用 multilingual MiniLM。程式不會自行下載模型、使用雲端推論或替 Ollama 拉取權重。缺少本機檔案、依賴或超過時限時，向量搜尋回傳空清單和原因，讓路由繼續用 BM25、別名與短詞比對。設定 `model=off` 可完全關閉向量搜尋。

## 安裝

使用 Python 3.13。在可信任的虛擬環境中安裝 NumPy、ONNX Runtime 和 Tokenizers。純關鍵字或用現有 Ollama 服務時可省略這一步。

```powershell
python -m pip install -e ".[semantic]"
```

若目標主機離線，可先在相同平台和 Python 版本的連網環境建立 wheel，再把整個 `wheelhouse` 及模型檔複製到目標主機。

```powershell
python -m pip wheel --wheel-dir wheelhouse ".[semantic]"
python -m pip install --no-index --find-links wheelhouse "skill-router[semantic]"
```

### 選一個模型

下表連到官方倉庫的固定版本，兩個模型各需一份 ONNX 與 tokenizer。把權重存成 `model.onnx`，把 tokenizer 存成 `tokenizer.json`，路徑如下。上游發佈的 [E5 ONNX 檔案](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx) 沒有 AVX2 量化版，此處以通用 FP32 作 CPU 對照。

| 設定 | 官方權重 | tokenizer | 前綴與長度上限 |
| --- | --- | --- | --- |
| `minilm` | [QUInt8 AVX2，118 MB](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42/onnx/model_quint8_avx2.onnx) | [9 MB](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42/tokenizer.json) | 無前綴，128 tokens |
| `e5` | [FP32，470 MB](https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model.onnx) | [17 MB](https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/tokenizer.json) | 查詢加 `query: `，文件加 `passage: `，512 tokens |

```text
~/.skill-router/models/
├── minilm/
│   ├── model.onnx
│   └── tokenizer.json
└── e5/
    ├── model.onnx
    └── tokenizer.json
```

`model_dir` 可直接指向包含兩個檔案的資料夾。未指定時依序使用 `SKILL_ROUTER_MODELS` 下的模型子目錄與預設目錄。若指向另一個模型的檔案，會以 `model_mismatch` 拒絕載入。要換版本，請用自訂 ONNX 介面。

| 模型 | 本機檔名 | SHA-256 |
| --- | --- | --- |
| MiniLM | `model.onnx` | `98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f` |
| MiniLM | `tokenizer.json` | `2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8` |
| E5 | `model.onnx` | `ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665` |
| E5 | `tokenizer.json` | `0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39` |

若模型放在專案的 `.local/models`，可在當次 PowerShell 設定並驗證。整合測試會用到兩個模型，且需要安裝開發依賴。單獨使用其中一個模型時不必下載另一個。

```powershell
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
Get-ChildItem -File -Recurse $env:SKILL_ROUTER_MODELS | Get-FileHash -Algorithm SHA256
$env:SKILL_ROUTER_MODEL_TESTS = '1'
python -m pytest -q tests/test_embeddings.py
```

## 查詢與快取

```python
from pathlib import Path
from skill_router.embeddings import semantic_search

documents = {"pdf": "Create PDF documents", "qa": "Test websites"}
rows, status = semantic_search(
    "匯出 PDF", documents, {"model": "minilm", "timeout": 20},
    Path(".local/vectors.sqlite"),
)
print(rows, status)
```

只把當前合格的候選交給向量搜尋。成功時結果是依 cosine 由高至低排列的所有 `(id, score)`，同分時依識別碼排序。分數沒有跨模型可比性，請為每個模型分開校準，避免直接把相似度當成正確率。

- `status` 回傳 `model`、`space`、命中的文件筆數 `cache_hits` 與 `fallback`。成功時還包含實際模型、版本、向量維度及後端。正常停用時 `fallback` 也是 `None`。
- `timeout` 單位為秒，預設 5，最多 60。第一次建立數百筆索引建議用 20 秒。時限包含等待同一程序的前一筆推論、啟動模型與向量計算。逾時會停止當次推論程序，回傳 `timeout`。等待其他查詢時超過時限只取消當前排隊的請求。
- 每個 Python 主程序按需啟動一個可重用的本機推論程序，保留最近一個 ONNX 模型。多次獨立 CLI 呼叫只能共用磁碟向量。模型載入失敗時，請先檢查 `model_missing`、`model_mismatch`、`dependency_missing` 與 `invalid_model_spec`。
- 向量資料庫只存模型空間識別、描述雜湊與文件向量。當次查詢及其向量不寫入資料庫。文件向量仍應視為私有資料。相同描述可共用向量，切換模型、權重、分詞器、前綴、pooling、維度或正規化時空間會改變。
- 本機 ONNX 每批 16 筆完整寫入一次。逾時後已完成批次可重用，當次不會給出不完整排名。動態量化模型逐筆編碼，避免同批其他文件改變量化比例。Ollama 需在整次推論前後確認相同 digest 才發布快取。

## 自訂 ONNX

設定 `model=onnx` 與 `model_dir`。僅使用可信任的獨立 `model.onnx`、本機 `tokenizer.json` 和同一目錄中的 `model.json`。後者必須明確指定前處理、輸入映射、輸出形狀與降維方式。以下示範 MiniLM 相容的設定。

```json
{
  "name": "local-multilingual",
  "revision": "v1",
  "query_prefix": "",
  "document_prefix": "",
  "max_length": 128,
  "pad_token": "<pad>",
  "inputs": {
    "input_ids": "input_ids",
    "attention_mask": "attention_mask",
    "token_type_ids": "token_type_ids"
  },
  "output": "last_hidden_state",
  "pooling": "mean",
  "normalize": true,
  "dimension": 384
}
```

`inputs` 的值是 ONNX graph 的實際輸入名稱。若模型只需要兩個輸入，省略 `token_type_ids`。支援 int32 與 int64。輸入需支援變長序列。`mean` 使用 attention mask 排除 padding，`cls` 取第一個 token，兩者輸出來源形狀須為 `[batch, tokens, dimension]`。已產生 `[batch, dimension]` 的模型使用 `sentence`。`normalize` 控制快取前的 L2 正規化，最終排名一律用 cosine。

## 本機 Ollama

設定 `model=ollama`、`ollama_model` 與可選的 `ollama_port`（預設 11434）。名稱省略 tag 時使用 `:latest`。請先在本機準備好 embedding 模型，依 [Ollama 官方說明](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features) 在伺服器停用雲端功能並重啟。

程式只向 `127.0.0.1` 的指定埠連線，不接受遠端 URL、重新導向或雲端 tag。送出文字前檢查 [`/api/status`](https://github.com/ollama/ollama/blob/main/server/routes.go) 的 `cloud.disabled` 必須為布林值 `true`，且 `/api/tags` 需列出相符的本機模型與 digest。較舊的伺服器若缺少這項狀態會回傳 `ollama_unverified`。確認後才呼叫 [`/api/embed`](https://docs.ollama.com/api/embed)。這些檢查仍依賴使用者信任該埠上的本機服務。

## 實測範圍

在 Windows AMD64、支援 AVX2、Python 3.13.9、ONNX Runtime 1.27.0、Tokenizers 0.22.2 的環境，以 240 筆只差編號的合成英文描述測試。每個模型新啟一個程序、使用獨立的空向量空間，接著在相同程序做 10 次暖查詢。

| 模型 | 首次建立與查詢，1 次 | 暖查詢中位數，10 次 |
| --- | ---: | ---: |
| MiniLM QUInt8 AVX2 | 6.09 秒 | 24.4 ms |
| E5 FP32 | 6.40 秒 | 31.8 ms |

此數字只涵蓋 `semantic_search` 介面。冷啟動包含推論程序、載入權重、向量計算及 SQLite 寫入。暖查詢包含當次查詢推論、讀取 240 筆向量及排序。樣本不足以估計尾端延遲或判定路由品質。已驗證兩份固定權重及 MiniLM 相容的自訂 ONNX。Ollama 僅用本機模擬伺服器驗證資料流與拒絕行為。
