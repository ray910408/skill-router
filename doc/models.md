# Local semantic search

Skill Router starts with multilingual MiniLM. You provide the model files. The router never downloads weights, pulls an Ollama model or sends embedding requests to a cloud provider. If a model or dependency is missing, or inference times out, vector search returns an empty list and a reason. Recall can still use BM25 and aliases, with lexical-only confidence. Set `model` to `off` to disable semantic search.

## Install the ONNX dependencies

Use Python 3.13 or later in a trusted virtual environment. For ONNX models, install NumPy, ONNX Runtime and Tokenizers from the project root. Keyword search and an existing local Ollama server can run without this extra.

```powershell
python -m pip install -e ".[semantic]"
```

For an offline installation, build wheels on a connected machine with the same platform and Python version.

```powershell
python -m pip wheel --wheel-dir wheelhouse ".[semantic]"
```

Copy the entire `wheelhouse` directory and the model files to the offline machine. From the directory containing `wheelhouse`, run the offline installer.

```powershell
python -m pip install --no-index --find-links wheelhouse "skill-router[semantic]"
```

## Choose a model

Download one pair of files from the pinned upstream revisions. Save the weights as `model.onnx` and the tokenizer as `tokenizer.json`. The [official E5 ONNX directory](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx) has no quantized AVX2 build at this revision, so the CPU comparison uses FP32.

| Setting | Weights | Tokenizer | Input format |
| --- | --- | --- | --- |
| `minilm` | [QUInt8 AVX2, 118 MB](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42/onnx/model_quint8_avx2.onnx) | [9 MB](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42/tokenizer.json) | No prefix, up to 128 tokens |
| `e5` | [FP32, 470 MB](https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model.onnx) | [17 MB](https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/tokenizer.json) | `query: ` for queries and `passage: ` for documents, up to 512 tokens |

The default layout keeps each model in its own directory.

```text
~/.skill-router/models/
├── minilm/
│   ├── model.onnx
│   └── tokenizer.json
└── e5/
    ├── model.onnx
    └── tokenizer.json
```

Set `model_dir` to the directory containing the two files to override the path for one model. Otherwise, the router looks under `SKILL_ROUTER_MODELS` if set, or `~/.skill-router/models` by default. A checksum mismatch produces `model_mismatch`. To load another revision, follow the [custom ONNX instructions](#custom-onnx-models).

| Model | Local filename | SHA-256 |
| --- | --- | --- |
| MiniLM | `model.onnx` | `98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f` |
| MiniLM | `tokenizer.json` | `2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8` |
| E5 | `model.onnx` | `ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665` |
| E5 | `tokenizer.json` | `0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39` |

If you store models under `.local/models` in this project, use the following PowerShell commands to verify the files and run the integration tests. The environment variables apply to the current session. The tests require both models and the development dependencies. For everyday use, install only the model you need.

```powershell
$env:SKILL_ROUTER_MODELS = (Resolve-Path '.local/models').Path
Get-ChildItem -File -Recurse $env:SKILL_ROUTER_MODELS | Get-FileHash -Algorithm SHA256
$env:SKILL_ROUTER_MODEL_TESTS = '1'
python -m pytest -q tests/test_embeddings.py
```

## Query and cache behavior

Pass only candidates eligible for the current task. This example uses a separate SQLite cache for document vectors.

```python
from pathlib import Path
from skill_router.embeddings import semantic_search

documents = {"pdf": "Create PDF documents", "qa": "Test websites"}
rows, status = semantic_search(
    "Export a PDF", documents, {"model": "minilm", "timeout": 20},
    Path(".local/vectors.sqlite"),
)
print(rows, status)
```

On success, `rows` contains all `(id, score)` pairs in descending order of cosine similarity. Ties sort by ID. [Calibrate](calibration.md) each model separately. Similarity scores vary between models and do not estimate the probability of a correct match.

- **Status.** Inspect `model`, `space`, `cache_hits` and `fallback`. Successful searches also identify the loaded model, revision, dimensions and backend. An intentionally disabled model reports `fallback=None`.
- **Timeout.** The default is 5 seconds and the maximum is 60. Try 20 seconds for a first run over several hundred descriptions. The budget includes waiting for the worker, loading the model and computing vectors. An active request that times out stops its worker. A request that times out in the queue leaves the running request alone.
- **Worker lifetime.** Each Python process starts one reusable worker on demand. It retains the most recently loaded ONNX model. Separate CLI invocations share only the disk cache. If loading fails, check for `model_missing`, `model_mismatch`, `dependency_missing` or `invalid_model_spec`.
- **Batched requests.** The local embedding interface can rank a whole task and up to eight steps with one worker call, one document cache lookup and a shared timeout. It scores each query independently. ONNX encodes each text separately for consistent quantization. The Ollama adapter sends all query strings in one local embedding request. Document cache misses may require additional calls. A failed batch returns no partial rankings.
- **Privacy and isolation.** SQLite stores a vector space ID, description hashes and document vectors. It stores neither the task text nor its vector. Treat document vectors as private. Identical descriptions can share a vector. Changes to models, weights, tokenizers, prefixes, pooling, dimensions or normalization create a different vector space.
- **Warm queries.** The shared worker retains normalized matrices for the four most recently used catalogs of the built-in ONNX models, so agents or projects with different eligible skills can alternate. A matching request sends a catalog digest in place of the documents. The worker checks the embedding space and the SQLite file generation before reuse. A changed catalog, restart, replaced cache or model switch triggers a reload within the original timeout. One catalog may hold up to 4,096 entries and 262,144 total identifier characters, and all retained catalogs together up to 4,096 distinct descriptions, about 12 MiB of vectors at 384 dimensions. The least recently used catalog is dropped first. Larger catalogs, custom models and WAL vector caches use the ordinary SQLite path, which still scores ONNX vectors with NumPy. Only document vectors enter the resident catalog.
- **Partial progress.** ONNX saves completed batches of up to 16 documents. They remain available after a timeout, while the timed-out request returns no partial ranking. Encoding each document separately prevents other inputs from changing dynamic quantization scales. Ollama results enter the cache only after the model digest matches before and after inference.

## Check the saved model

In Dashboard Settings, click the local model check button for the active project. Run the following command to check from a terminal.

```powershell
skill-router model-check --project .
```

Include `--db` if you use a separate catalog database. The check uses the project's saved effective model and timeout. Apply pending settings before checking them. It runs a synthetic query and document through the local embedding pipeline and discards their temporary vector cache. The first check can include model loading time.

- `ready` means the model embedded and ranked the sample. The response includes the local `backend` and vector `dimension`.
- `disabled` means the effective model is `off`.
- `unavailable` includes a `fallback` code such as `model_missing`, `dependency_missing` or `timeout`. Routing can still use keyword search.

The CLI reports the configuration snapshot in `revision`. A completed check returns exit code zero for all three statuses. Scripts can read `status` to determine readiness.

## Custom ONNX models

Set `model` to `onnx` and point `model_dir` to a trusted standalone `model.onnx`, its local `tokenizer.json` and a `model.json` file. The last file specifies preprocessing, input names, output shape and pooling. This example describes a MiniLM-compatible model.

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

The values in `inputs` must match the ONNX graph's input names. Omit `token_type_ids` if the model takes only two inputs. Inputs must support variable-length sequences and use `int32` or `int64`.

| Pooling | Expected output shape | How the vector is computed |
| --- | --- | --- |
| `mean` | `[batch, tokens, dimension]` | Average the tokens after excluding padding with the attention mask. |
| `cls` | `[batch, tokens, dimension]` | Take the first token. |
| `sentence` | `[batch, dimension]` | Use the sentence vector directly. |

`normalize` controls L2 normalization before caching. Ranking always uses cosine similarity.

## Local Ollama

Set `model` to `ollama` and specify `ollama_model`. The router appends `:latest` when the model has no tag. The optional `ollama_port` defaults to 11434. Install the embedding model locally, [disable cloud features on the server](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features) and restart Ollama.

The router connects only to `127.0.0.1` on the selected port. It rejects remote URLs, redirects and cloud tags. Before sending text, it checks that [`/api/status`](https://github.com/ollama/ollama/blob/main/server/routes.go) reports a boolean `true` for `cloud.disabled` and that `/api/tags` lists the local model and its digest. Older servers that lack this status produce `ollama_unverified`. The router calls [`/api/embed`](https://docs.ollama.com/api/embed) only after these checks pass. You still need to trust the local service listening on that port.

## Measurement scope

The reference run used Windows AMD64 with AVX2, Python 3.13.9, ONNX Runtime 1.27.0 and Tokenizers 0.22.2. It used 240 synthetic English descriptions that differed only by an identifying number. Each model started in a new process with an empty vector space, followed by 10 warm queries in the same process.

| Model | First index build and query, one run | Median warm query, 10 runs |
| --- | ---: | ---: |
| MiniLM QUInt8 AVX2 | 6.09 s | 24.4 ms |
| E5 FP32 | 6.40 s | 31.8 ms |

These timings cover `semantic_search` alone. Cold timing includes worker startup, weight loading, vector computation and SQLite writes. Warm timing includes query inference, reading 240 vectors and ranking them. The sample is too small to estimate tail latency or judge routing quality. Tests used the pinned weights and a MiniLM-compatible custom ONNX model. A local mock server exercised the Ollama request and rejection paths. A live Ollama installation remains unverified.
