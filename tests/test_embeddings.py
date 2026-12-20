"""Model tests are offline. Only opt-in cases need actual ONNX files."""

import json
import math
import os
import shutil
import sqlite3
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from skill_router import embeddings as emb

DOCS = {"b": "document b", "a": "document a"}


@pytest.fixture(scope="module", autouse=True)
def stop_worker():
    yield
    emb._worker.close()


def test_disabled_empty_and_missing_never_start_inference(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILL_ROUTER_MODELS", str(tmp_path))
    monkeypatch.setattr(emb._worker, "call", lambda *args: pytest.fail("unexpected worker"))
    db = tmp_path / "vectors.db"
    rows, status = emb.semantic_search("test", DOCS, {"model": "off"}, db)
    assert rows == [] and status["fallback"] is None
    assert emb.semantic_search("test", {}, {}, db)[1]["fallback"] is None
    _, status = emb.semantic_search("test", DOCS, {"model_dir": ""}, db)
    assert status == {
        "model": "minilm",
        "space": None,
        "cache_hits": 0,
        "fallback": "model_missing",
    }
    assert not db.exists()


@pytest.mark.parametrize(
    "config",
    [
        {"model": "cloud"},
        {"model": "onnx"},
        {"timeout": True},
        {"timeout": math.nan},
        {"model_dir": "//not-local/share"},
        {"model": "ollama", "ollama_model": "remote:cloud"},
        {"model": "ollama", "ollama_model": "foo", "ollama_port": 65536},
        {"model": "ollama", "ollama_model": "foo", "ollama_url": "http://external.invalid"},
    ],
)
def test_invalid_configuration_never_connects(tmp_path, config):
    rows, status = emb.semantic_search("q", DOCS, config, tmp_path / "vectors.db")
    assert rows == [] and status["fallback"] == "invalid_config"


@pytest.mark.parametrize("query, docs", [("", DOCS), ("q", {"bad": 123}), ("q", {"": "doc"})])
def test_invalid_input(query, docs, tmp_path):
    assert emb.semantic_search(query, docs, {}, tmp_path / "db")[1]["fallback"] == "invalid_input"


def test_custom_model_requires_an_explicit_spec(tmp_path):
    for name in ("model.onnx", "tokenizer.json", "model.json"):
        (tmp_path / name).write_text("{}", encoding="utf-8")
    config = {"model": "onnx", "model_dir": tmp_path}
    rows, status = emb.semantic_search("q", DOCS, config, tmp_path / "vectors.db")
    assert rows == [] and status["fallback"] == "invalid_model_spec"
    assert str(tmp_path) not in json.dumps(status)


def test_pooling_respects_padding_and_output_rank():
    np = pytest.importorskip("numpy")
    mask = np.array([[1, 1, 0]])
    values = np.array([[[2, 3], [4, 1], [99, 99]]])
    assert emb._pool(values, mask, "mean").tolist() == [[3, 2]]
    assert emb._pool(values, mask, "cls").tolist() == [[2, 3]]
    assert emb._pool(values[:, 1], mask, "sentence").tolist() == [[4, 1]]
    with pytest.raises(emb._Unavailable, match="invalid_output"):
        emb._pool(values, mask, "sentence")
    with pytest.raises(emb._Unavailable, match="invalid_output"):
        emb._pool(values[:, 1], mask, "mean")


@pytest.fixture
def ollama():
    """Fixture endpoint. Changing digest simulates two identically sized embeddings."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, payload, status=200):
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            server.calls.append(self.path)
            if self.path == "/api/status":
                self.reply({"cloud": {"disabled": server.disabled}}, server.status)
            elif self.path == "/api/tags":
                self.reply({"models": [server.model]})
            else:
                self.reply({}, 404)

        def do_POST(self):
            server.calls.append(self.path)
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.inputs.extend(request["input"])
            if server.change:
                server.model["digest"] = "c" * 64
            rows = [
                server.bad
                if server.bad is not None and text.startswith("document")
                else [0.0, 2.0]
                if text.endswith(" b")
                else [1.0, 0.0]
                for text in request["input"]
            ]
            self.reply({"model": request["model"], "embeddings": rows})

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.status, server.disabled = 200, True
        server.model = {"name": "test:latest", "digest": "a" * 64}
        server.inputs, server.calls = [], []
        server.bad, server.change = None, False
        server.config = {
            "model": "ollama",
            "ollama_model": "test",
            "ollama_port": server.server_port,
        }
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize("status,disabled", [(200, False), (200, "true"), (302, True), (404, True)])
def test_ollama_requires_positive_local_only_confirmation(ollama, status, disabled, tmp_path):
    ollama.status, ollama.disabled = status, disabled
    rows, info = emb.semantic_search("private", DOCS, ollama.config, tmp_path / "db")
    assert rows == [] and info["fallback"] == "ollama_unverified"
    assert ollama.calls == ["/api/status"]
    assert not ollama.inputs


def test_ollama_refuses_remote_model_before_transmitting_text(ollama, tmp_path):
    ollama.model["remote_host"] = "example.invalid"
    _, info = emb.semantic_search("private", DOCS, ollama.config, tmp_path / "db")
    assert info["fallback"] == "ollama_unverified"
    assert not ollama.inputs


def test_cache_is_content_and_space_specific_and_does_not_store_text(ollama, tmp_path):
    db = tmp_path / "空 白" / "cache.sqlite"
    docs = {**DOCS, "c": "document a"}
    rows, cold = emb.semantic_search("secret task", docs, ollama.config, db)
    assert rows == [("a", 1), ("c", 1), ("b", 0)]
    assert cold["cache_hits"] == 0 and cold["dimension"] == 2
    assert ollama.inputs.count("document a") == 1
    assert b"secret task" not in db.read_bytes() and b"document a" not in db.read_bytes()
    docs["b"] = "changed"
    ollama.inputs.clear()
    _, warm = emb.semantic_search("new task", docs, ollama.config, db)
    assert warm["cache_hits"] == 2 and warm["space"] == cold["space"]
    assert ollama.inputs == ["new task", "changed"]
    ollama.model["digest"] = "b" * 64
    _, other = emb.semantic_search("new task", docs, ollama.config, db)
    assert other["cache_hits"] == 0 and other["space"] != cold["space"]


def test_steps_share_one_worker_call_and_one_cache_read(ollama, tmp_path, monkeypatch):
    db = tmp_path / "vectors.sqlite"
    prompts = ["whole private request", "step a", "step b"]
    calls = []
    original = emb._worker.call

    def invoke(data, timeout):
        calls.append(timeout)
        return original(data, timeout)

    monkeypatch.setattr(emb._worker, "call", invoke)
    rows, status = emb.semantic_search_many(prompts, DOCS, ollama.config, db)
    assert len(calls) == 1 and status["cache_hits"] == 0
    assert [row[0][0] for row in rows] == ["a", "a", "b"]
    assert ollama.inputs == [*prompts, *DOCS.values()]
    assert ollama.calls.count("/api/embed") == 2
    assert not any(p.encode() in db.read_bytes() for p in prompts)
    ollama.inputs.clear()
    repeat, warm = emb.semantic_search_many(prompts, DOCS, ollama.config, db)
    assert repeat == rows and warm["cache_hits"] == len(DOCS)
    assert ollama.inputs == prompts


@pytest.mark.parametrize("queries", [[], ["ok", ""], ["q"] * 10, ["x" * 65536, "y"], "q", [None]])
def test_invalid_step_batch_never_starts_worker(queries, tmp_path, monkeypatch):
    monkeypatch.setattr(emb._worker, "call", lambda *args: pytest.fail("unexpected worker"))
    rows, info = emb.semantic_search_many(queries, DOCS, {"model": "minilm"}, tmp_path / "cache")
    assert not rows and info["fallback"] == "invalid_input"


@pytest.mark.parametrize("bad", [[1], [math.nan, 0], [True, 0.5], [0, 0]])
def test_invalid_embedding_returns_no_partial_result(ollama, tmp_path, bad):
    ollama.bad = bad
    db = tmp_path / "vectors.sqlite"
    rows, info = emb.semantic_search("q", DOCS, ollama.config, db)
    assert rows == [] and info["fallback"] == "invalid_output"
    with closing(sqlite3.connect(db)) as db:
        assert db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0] == 0


def test_ollama_does_not_mix_weights_if_model_changes_mid_query(ollama, tmp_path):
    ollama.change = True
    rows, info = emb.semantic_search("q", DOCS, ollama.config, tmp_path / "db")
    assert rows == [] and info["fallback"] == "ollama_model_changed"


def test_timeout_stops_worker_and_next_query_can_recover(ollama, tmp_path):
    db = tmp_path / "vectors.db"
    emb._worker.close()
    rows, info = emb.semantic_search("task", DOCS, {**ollama.config, "timeout": 0.0001}, db)
    assert rows == [] and info["fallback"] == "timeout"
    assert emb._worker.child is None
    assert emb.semantic_search("task", DOCS, ollama.config, db)[0] == [("a", 1), ("b", 0)]


def test_completed_local_batches_survive_timeout_without_partial_ranking(tmp_path, monkeypatch):
    class Encoder(emb._Onnx):
        def __init__(self):
            self.spec = {"name": "test", "revision": "v1", "normalize": True, "dimension": 2}
            self.space = "test"
            self.runtime = {}
            self.interrupt = True

        def encode(self, texts, query):
            if self.interrupt and not query and len(texts) < 16:
                raise TimeoutError
            return [[1.0, 0.0] for _ in texts]

    encoder = Encoder()
    monkeypatch.setattr(emb, "_load", lambda *args: encoder)
    for name in ("tokenizer.json", "model.onnx"):
        (tmp_path / name).touch()
    db = tmp_path / "vectors.db"
    options = {"model": "minilm", "model_dir": tmp_path}
    docs = {str(i): f"entry {i}" for i in range(17)}
    rows, status = emb._evaluate("q", docs, options, db)
    assert rows == [] and status["fallback"] == "timeout"
    encoder.interrupt = False
    rows, status = emb._evaluate("q", docs, options, db)
    assert len(rows) == 17 and status["cache_hits"] == 16
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE vectors SET vector=? WHERE digest=?", (bytes(16), emb._hash("entry 0"))
        )
    rows, status = emb._evaluate("q", docs, options, db)
    assert len(rows) == 17 and status["cache_hits"] == 16


@pytest.mark.skipif(
    os.environ.get("SKILL_ROUTER_MODEL_TESTS") != "1",
    reason="set SKILL_ROUTER_MODEL_TESTS=1 with both official artifacts installed",
)
def test_real_models_are_isolated_and_custom_onnx_uses_explicit_metadata(tmp_path):
    db = tmp_path / "vectors.sqlite"
    docs = {"pdf": "Create PDF documents", "qa": "Test and fix websites"}
    config = {"timeout": 30, "model_dir": ""}
    spaces = []
    for model in ("minilm", "e5"):
        rows, cold = emb.semantic_search("匯出 PDF", docs, {**config, "model": model}, db)
        assert cold["fallback"] is None, cold
        assert cold["dimension"] == 384 and cold["cache_hits"] == 0
        assert rows[0][0] == "pdf"
        assert cold["space"] not in spaces
        spaces.append(cold["space"])
        _, warm = emb.semantic_search("壓測", docs, {**config, "model": model}, db)
        assert warm["space"] == cold["space"] and warm["cache_hits"] == 2
        batched, info = emb.semantic_search_many(
            ["匯出 PDF", "Test and fix websites"], docs, {**config, "model": model}, db
        )
        assert batched[0] == rows and batched[1][0][0] == "qa"
        assert info["cache_hits"] == 2 and info["space"] == cold["space"]

    root = Path(emb._options("minilm", config)["model_dir"])
    for file in ("tokenizer.json", "model.onnx"):
        shutil.copyfile(root / file, tmp_path / file)
    spec = emb._spec("minilm", root)
    (tmp_path / "model.json").write_text(json.dumps(spec), encoding="utf-8")
    custom = {"model": "onnx", "model_dir": tmp_path, "timeout": 30}
    _, result = emb.semantic_search("測試 " * 210, docs, custom, db)
    assert result["fallback"] is None and result["max_length"] == 128
    assert result["space"] not in spaces and result["cache_hits"] == 0
    spec["query_prefix"] = "query: "
    (tmp_path / "model.json").write_text(json.dumps(spec), encoding="utf-8")
    _, changed = emb.semantic_search("測試", docs, custom, db)
    assert changed["fallback"] is None and changed["space"] != result["space"]
