"""Bounded local vector search. Only a document hash and its vector enter SQLite."""

from __future__ import annotations

import atexit
import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from contextlib import closing
from functools import lru_cache
from itertools import batched
from pathlib import Path

_MODELS = {
    "minilm": (
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
        "e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
        "98a01d88b7de996cdea58c32ca71208c09968d143798814b2ea09d3439dc334f",
        "2c3387be76557bd40970cec13153b3bbf80407865484b209e655e5e4729076b8",
    ),
    "e5": (
        "intfloat/multilingual-e5-small",
        "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    ),
}


class _Unavailable(Exception):
    """Public reason code only. Keep local paths, text and server messages out of reports."""


def _hash(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def _space(settings: dict) -> str:
    return _hash(json.dumps({"format": 1, **settings}, sort_keys=True, allow_nan=False))


def _spec(model: str, folder: Path) -> dict:
    if model in _MODELS:
        name, revision, *_ = _MODELS[model]
        return {
            "name": name,
            "revision": revision,
            "query_prefix": "query: " if model == "e5" else "",
            "document_prefix": "passage: " if model == "e5" else "",
            "max_length": 512 if model == "e5" else 128,
            "inputs": {key: key for key in ("input_ids", "attention_mask", "token_type_ids")},
            "output": "last_hidden_state",
            "dimension": 384,
            "pooling": "mean",
            "normalize": True,
            "pad_token": "<pad>",
        }
    data = json.loads((folder / "model.json").read_text(encoding="utf-8"))
    required = ("name", "revision", "output", "pad_token")
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), str) and data[k].strip() for k in required
    ):
        raise _Unavailable("invalid_model_spec")
    inputs = data.get("inputs")
    if (
        not isinstance(inputs, dict)
        or not {"input_ids", "attention_mask"}
        <= inputs.keys()
        <= {"input_ids", "attention_mask", "token_type_ids"}
        or not all(isinstance(v, str) and v for v in inputs.values())
        or len(set(inputs.values())) != len(inputs)
        or type(data.get("max_length")) is not int
        or not 4 <= data["max_length"] <= 8192
        or type(data.get("dimension")) is not int
        or not 1 <= data["dimension"] <= 16384
        or type(data.get("normalize")) is not bool
        or data.get("pooling") not in ("mean", "cls", "sentence")
        or not all(isinstance(data.get(k), str) for k in ("query_prefix", "document_prefix"))
    ):
        raise _Unavailable("invalid_model_spec")
    return data


def _pool(output, mask, method):
    import numpy as np

    if method == "sentence":
        if output.ndim != 2 or len(output) != len(mask):
            raise _Unavailable("invalid_output")
        return output
    if output.ndim != 3 or output.shape[:2] != mask.shape:
        raise _Unavailable("invalid_output")
    if method == "cls":
        return output[:, 0, :]
    weights = mask.astype(np.float32)[..., None]
    return (output * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1)


class _Onnx:
    def __init__(self, model: str, folder: Path):
        self.spec = spec = _spec(model, folder)
        import onnxruntime as ort
        import tokenizers

        ort.disable_telemetry_events()
        # Standalone bytes keep inference independent of untracked external data files.
        weights = (folder / "model.onnx").read_bytes()
        tokenizer = (folder / "tokenizer.json").read_bytes()
        hashes = (hashlib.sha256(weights).hexdigest(), hashlib.sha256(tokenizer).hexdigest())
        if model in _MODELS and hashes != _MODELS[model][2:]:
            raise _Unavailable("model_mismatch")
        self.runtime = {
            "backend": "onnxruntime-cpu",
            "runtime": ort.__version__,
            "precision": {"minilm": "quint8-avx2", "e5": "fp32"}.get(model, "custom"),
            "weights_sha256": hashes[0],
            "max_length": spec["max_length"],
        }
        self.space = _space(
            {
                "model": model,
                "spec": spec,
                "hashes": hashes,
                "runtime": ort.__version__,
                "tokenizers": tokenizers.__version__,
            }
        )
        self.tokenizer = tokenizers.Tokenizer.from_buffer(tokenizer)
        pad = self.tokenizer.token_to_id(spec["pad_token"])
        if pad is None:
            raise _Unavailable("invalid_model_spec")
        self.tokenizer.enable_padding(pad_id=pad, pad_token=spec["pad_token"])
        self.tokenizer.enable_truncation(max_length=spec["max_length"])
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.process_cpu_count() or 2)
        self.runtime["threads"] = options.intra_op_num_threads
        options.log_severity_level = 3
        self.session = ort.InferenceSession(
            weights, sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.dtypes = {p.name: p.type for p in self.session.get_inputs()}
        if (
            set(self.dtypes) != set(spec["inputs"].values())
            or any(t not in ("tensor(int64)", "tensor(int32)") for t in self.dtypes.values())
            or spec["output"] not in {p.name for p in self.session.get_outputs()}
        ):
            raise _Unavailable("invalid_model_spec")

    def encode(self, texts: list[str], query: bool) -> list[list[float]]:
        import numpy as np

        prefix = self.spec["query_prefix" if query else "document_prefix"]
        # One text per call prevents other documents changing dynamic quantization scales.
        result = []
        for text in texts:
            encoded = self.tokenizer.encode(prefix + text)
            if not encoded.ids or len(encoded.ids) > self.spec["max_length"]:
                raise _Unavailable("invalid_output")
            data = {
                "input_ids": encoded.ids,
                "attention_mask": encoded.attention_mask,
                "token_type_ids": encoded.type_ids,
            }
            inputs = {
                target: np.asarray(
                    [data[name]],
                    dtype=np.int32 if self.dtypes[target] == "tensor(int32)" else np.int64,
                )
                for name, target in self.spec["inputs"].items()
            }
            (output,) = self.session.run([self.spec["output"]], inputs)
            mask = inputs[self.spec["inputs"]["attention_mask"]]
            result.extend(_pool(output, mask, self.spec["pooling"]).tolist())
        return result


@lru_cache(maxsize=1)
def _load(model: str, folder: Path, stamps: tuple) -> _Onnx:
    # Reuse the actual in-memory weights until any artifact changes. The SQLite key
    # is still the full content hash, never a timestamp or a dimension alone.
    return _Onnx(model, folder)


class _Ollama:
    """Never use an environment URL, proxy, redirect, cloud tag or auto-pull."""

    def __init__(self, config: dict):
        self.name = config["ollama_model"]
        self.port = config["ollama_port"]
        self.timeout = config["timeout"]
        self.digest = self._local_digest()
        self.runtime = {"backend": "ollama-local"}
        self.spec = {"name": self.name, "revision": self.digest, "normalize": True}
        self.space = None

    def _request(self, route: str, data: dict | None = None) -> dict:
        with closing(
            http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        ) as conn:
            body = json.dumps(data).encode() if data else None
            conn.request(
                "POST" if body else "GET",
                f"/api/{route}",
                body,
                {"Content-Type": "application/json"},
            )
            response = conn.getresponse()
            if response.status != 200:
                raise _Unavailable("ollama_unverified" if route != "embed" else "ollama_error")
            limit = 8 * 1024 * 1024
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise _Unavailable("invalid_output")
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise _Unavailable("invalid_output")
            return result

    def _local_digest(self) -> str:
        cloud = self._request("status").get("cloud")
        if not isinstance(cloud, dict) or cloud.get("disabled") is not True:
            raise _Unavailable("ollama_unverified")
        models = self._request("tags").get("models")
        if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
            raise _Unavailable("ollama_unverified")
        for model in models:
            if model.get("name") != self.name:
                continue
            digest = model.get("digest")
            if (
                model.get("remote_host")
                or model.get("remote_model")
                or not isinstance(digest, str)
                or not re.fullmatch(r"[a-f0-9]{64}", digest)
            ):
                raise _Unavailable("ollama_unverified")
            return digest
        raise _Unavailable("ollama_model_missing")

    def encode(self, texts: list[str], query: bool) -> list[list[float]]:
        response = self._request("embed", {"model": self.name, "input": texts, "truncate": False})
        rows = response.get("embeddings")
        if (
            response.get("model") != self.name
            or not isinstance(rows, list)
            or len(rows) != len(texts)
            or not all(isinstance(row, list) for row in rows)
        ):
            raise _Unavailable("invalid_output")
        if query:
            self.spec["dimension"] = len(rows[0])
            self.space = _space({"model": "ollama", "spec": self.spec, "truncate": False})
        return rows


def _vector(values, spec: dict) -> tuple[float, ...]:
    if (
        not isinstance(values, list | tuple)
        or len(values) != spec["dimension"]
        or not 1 <= len(values) <= 16384
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)
    ):
        raise _Unavailable("invalid_output")
    norm = math.hypot(*values)
    if not math.isfinite(norm) or norm <= 0:
        raise _Unavailable("invalid_output")
    if spec["normalize"]:
        return tuple(v / norm for v in values)
    return tuple(values)


def _rank(
    encoder, query: str | list[str], documents: dict[str, str], cache: Path, status: dict
) -> list:
    batch_query = isinstance(query, list)
    queries = query if batch_query else [query]
    targets = [_vector(row, encoder.spec) for row in encoder.encode(queries, query=True)]
    if len(targets) != len(queries):
        raise _Unavailable("invalid_output")
    dimension = len(targets[0])
    space = encoder.space
    status.update(
        space=space,
        name=encoder.spec["name"],
        revision=encoder.spec["revision"],
        dimension=dimension,
        **encoder.runtime,
    )
    keys = {key: _hash(text) for key, text in documents.items()}
    unique = {keys[key]: text for key, text in documents.items()}
    packed = struct.Struct(f"<{dimension}d")
    vectors = {}
    cache.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(cache, timeout=0.25)) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS vectors (space TEXT, digest TEXT, vector BLOB NOT NULL,"
            " PRIMARY KEY(space, digest)) WITHOUT ROWID"
        )
        for batch in batched(unique, 500, strict=False):
            marks = ",".join("?" for _ in batch)
            matches = db.execute(
                f"SELECT digest, vector FROM vectors WHERE space=? AND digest IN ({marks})",
                (space, *batch),
            )
            for digest, blob in matches:
                if isinstance(blob, bytes) and len(blob) == packed.size:
                    row = packed.unpack(blob)
                    norm = math.hypot(*row)
                    if math.isfinite(norm) and norm > 0:
                        vectors[digest] = row
        missing = [digest for digest in unique if digest not in vectors]
        status["cache_hits"] = sum(key in vectors for key in keys.values())

        def publish(digests):
            with db:
                db.executemany(
                    "INSERT OR REPLACE INTO vectors VALUES (?,?,?)",
                    ((space, k, packed.pack(*vectors[k])) for k in digests),
                )

        # No database write lock during inference. Never cache task text or its embedding.
        for chunk in batched(missing, 16, strict=False):
            encoded = encoder.encode([unique[k] for k in chunk], query=False)
            for digest, values in zip(chunk, encoded, strict=True):
                vectors[digest] = _vector(values, encoder.spec)
            # Complete local batches survive a timeout without returning partial rankings.
            if isinstance(encoder, _Onnx):
                publish(chunk)
        if isinstance(encoder, _Ollama):
            if encoder._local_digest() != encoder.digest:
                raise _Unavailable("ollama_model_changed")
            if missing:
                publish(missing)

    norms = {key: math.hypot(*v) for key, v in vectors.items()}
    rankings = []
    for target in targets:
        target_norm = math.hypot(*target)
        scores = {}
        for key, vector in vectors.items():
            score = math.sumprod(target, vector) / target_norm / norms[key]
            if not math.isfinite(score):
                raise _Unavailable("invalid_output")
            scores[key] = min(1.0, max(-1.0, score))
        rankings.append(
            sorted(
                ((key, scores[digest]) for key, digest in keys.items()), key=lambda x: (-x[1], x[0])
            )
        )
    return rankings if batch_query else rankings[0]


def _status(model: str, reason: str | None = None) -> dict:
    return {"model": model, "space": None, "fallback": reason, "cache_hits": 0}


def _evaluate(query, documents, config, cache):
    model = config["model"]
    status = _status(model)
    try:
        if model == "ollama":
            encoder = _Ollama(config)
        else:
            folder = Path(config["model_dir"])
            files = ["tokenizer.json", "model.onnx"]
            if model == "onnx":
                files.append("model.json")
            stamps = tuple(
                (stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns)
                for stat in ((folder / name).stat() for name in files)
            )
            encoder = _load(model, folder, stamps)
        return _rank(encoder, query, documents, Path(cache), status), status
    except _Unavailable as error:
        reason = str(error)
    except FileNotFoundError:
        reason = "model_missing"
    except ImportError:
        reason = "dependency_missing"
    except TimeoutError:
        reason = "timeout"
    except sqlite3.Error:
        reason = "cache_error"
    except (OSError, http.client.HTTPException):
        reason = "ollama_unavailable" if model == "ollama" else "io_error"
    except json.JSONDecodeError:
        reason = "invalid_output" if model == "ollama" else "invalid_model_spec"
    except Exception:
        # Arbitrary provider errors can contain source text, filenames or model data.
        reason = "inference_error"
    return [], _status(model, reason)


class _Worker:
    """One reusable isolated process. A deadline also bounds native library startup."""

    def __init__(self):
        self.lock = threading.Lock()
        self.child = None

    def close(self):
        child, self.child = self.child, None
        if child is not None:
            child.kill()
            child.wait(timeout=1)
            child.stdin.close()
            child.stdout.close()

    def call(self, data: bytes, timeout: float):
        deadline = time.monotonic() + timeout
        if not self.lock.acquire(timeout=timeout):
            raise TimeoutError
        try:
            if self.child is None or self.child.poll() is not None:
                self.close()
                self.child = subprocess.Popen(
                    [sys.executable, "-I", str(Path(__file__).resolve()), "--worker"],
                    env={
                        k: os.environ[k]
                        for k in ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "TMPDIR")
                        if k in os.environ
                    },
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            child = self.child
            replies = []

            def exchange():
                try:
                    child.stdin.write(data + b"\n")
                    child.stdin.flush()
                    replies.append(child.stdout.readline())
                except (OSError, ValueError):
                    pass

            task = threading.Thread(target=exchange, daemon=True)
            task.start()
            task.join(max(0, deadline - time.monotonic()))
            if task.is_alive():
                raise TimeoutError
            if not replies or not replies[0]:
                raise OSError("worker exited")
            return json.loads(replies[0])
        except BaseException:
            self.close()
            raise
        finally:
            self.lock.release()


_worker = _Worker()
atexit.register(_worker.close)


def _options(model: str, config: dict) -> dict:
    timeout = config.get("timeout", 5.0)
    if type(timeout) not in (float, int) or not 0 < timeout <= 60:
        raise _Unavailable("invalid_config")
    options = {"model": model, "timeout": timeout}
    if model == "ollama":
        name = config.get("ollama_model")
        port = config.get("ollama_port", 11434)
        if (
            type(port) is not int
            or not 1 <= port <= 65535
            or not isinstance(name, str)
            or not re.fullmatch(r"[\w.-]+(?::[\w.-]+)?", name)
            or "cloud" in name.lower()
            or any(k in config for k in ("url", "base_url", "ollama_url", "ollama_host"))
        ):
            raise _Unavailable("invalid_config")
        options.update(ollama_port=port, ollama_model=name if ":" in name else name + ":latest")
    else:
        folder = config.get("model_dir")
        if folder in (None, "") and model in _MODELS:
            folder = Path(os.environ.get("SKILL_ROUTER_MODELS") or "~/.skill-router/models") / model
        if not isinstance(folder, str | Path) or not str(folder).strip():
            raise _Unavailable("invalid_config")
        path = Path(folder).expanduser().absolute()
        if str(path).startswith(("\\\\", "//")):
            raise _Unavailable("invalid_config")
        if not path.is_dir():
            raise _Unavailable("model_missing")
        options["model_dir"] = str(path)
    return options


def semantic_search(
    query: str, documents: dict[str, str], config: dict, cache: Path
) -> tuple[list[tuple[str, float]], dict]:
    """Rank every eligible document by cosine. Empty results let the caller use lexical search."""
    if not isinstance(query, str):
        return [], _status(
            config.get("model", "minilm") if isinstance(config, dict) else "unknown",
            "invalid_input",
        )
    return _search(query, documents, config, cache)


def semantic_search_many(
    queries: list[str], documents: dict[str, str], config: dict, cache: Path
) -> tuple[list[list[tuple[str, float]]], dict]:
    """Rank the whole task and up to eight steps under one worker deadline."""
    if not isinstance(queries, list) or not 1 <= len(queries) <= 9:
        return [], _status(
            config.get("model", "minilm") if isinstance(config, dict) else "unknown",
            "invalid_input",
        )
    return _search(queries, documents, config, cache)


def _search(query, documents, config, cache):
    if not isinstance(config, dict):
        return [], _status("unknown", "invalid_config")
    model = config.get("model", "minilm")
    if model == "off":
        return [], _status(model)
    if model not in ("minilm", "e5", "onnx", "ollama"):
        return [], _status("unknown", "invalid_config")
    queries = query if isinstance(query, list) else [query]
    if (
        any(not isinstance(q, str) or not q.strip() for q in queries)
        or sum(map(len, queries)) > 65536
        or not isinstance(documents, dict)
        or any(
            not isinstance(k, str)
            or not k
            or not isinstance(v, str)
            or not v.strip()
            or len(v) > 65536
            for k, v in documents.items()
        )
    ):
        return [], _status(model, "invalid_input")
    if not documents:
        return [], _status(model)
    try:
        options = _options(model, config)
        path = str(Path(cache).absolute())
        if path.startswith(("\\\\", "//")):
            raise _Unavailable("invalid_config")
        data = json.dumps([query, documents, options, path], ensure_ascii=False).encode()
        rows, status = _worker.call(data, options["timeout"])
        if isinstance(query, list):
            return [[(key, score) for key, score in ranking] for ranking in rows], status
        return [(key, score) for key, score in rows], status
    except _Unavailable as exc:
        return [], _status(model, str(exc))
    except (TypeError, ValueError, RuntimeError):
        return [], _status(model, "invalid_config")
    except TimeoutError:
        return [], _status(model, "timeout")
    except OSError:
        return [], _status(model, "worker_error")


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    for line in sys.stdin.buffer:
        answer = _evaluate(*json.loads(line))
        print(json.dumps(answer, allow_nan=False), flush=True)
        del line, answer
