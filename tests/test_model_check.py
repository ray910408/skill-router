import json

import pytest

from skill_router import embeddings
from skill_router.cli import main
from skill_router.service import Router


def save(router, scope, **values):
    batch = router.preview([{"action": "config", "scope": scope, "values": values}])
    router.apply(batch["operation"])


def test_model_check_uses_project_settings_and_discards_synthetic_cache(tmp_path, monkeypatch):
    router = Router(tmp_path / "catalog.sqlite3", tmp_path, allow_external=True)
    save(router, "global", model="minilm", timeout=10, mode="jev")
    save(router, "project", model="e5", timeout=0.8, model_dir=str(tmp_path / "weights"))
    paths = []

    def check(query, documents, config, cache):
        assert query == "Find a blue notebook."
        assert documents == {"sample": "A notebook with a blue cover."}
        assert config == {
            "model": "e5",
            "model_dir": str(tmp_path / "weights"),
            "timeout": 0.8,
            "ollama_model": "",
            "ollama_port": 11434,
        }
        assert not cache.exists()
        cache.write_bytes(b"synthetic vectors")
        paths.append(cache.parent)
        return [("sample", 0.9)], {
            "model": "e5",
            "backend": "onnxruntime-cpu",
            "dimension": 384,
            "name": "internal model name",
            "revision": "internal model revision",
            "space": "internal vector space",
        }

    monkeypatch.setattr(embeddings, "semantic_search", check)
    revision = router.config()["revision"]
    assert paths == []
    catalog_vectors = router.database.with_suffix(".vectors.sqlite")
    catalog_vectors.write_bytes(b"existing catalog vectors")
    assert router.model_check() == {
        "status": "ready",
        "model": "e5",
        "backend": "onnxruntime-cpu",
        "dimension": 384,
        "fallback": None,
        "revision": revision,
    }
    assert len(paths) == 1 and not paths[0].exists()
    assert router.config()["revision"] == revision
    assert catalog_vectors.read_bytes() == b"existing catalog vectors"


def test_cli_checks_disabled_model_without_inference(tmp_path, capsys, monkeypatch):
    router = Router(tmp_path / "db.sqlite3", tmp_path)
    save(router, "project", model="off")

    def prohibited(*args):
        pytest.fail("Disabled model triggered inference")

    monkeypatch.setattr(embeddings, "semantic_search", prohibited)
    assert main(["model-check", "--project", str(tmp_path), "--db", str(router.database)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "status": "disabled",
        "model": "off",
        "backend": None,
        "dimension": None,
        "fallback": None,
        "revision": router.config()["revision"],
    }


def test_model_check_reports_missing_model(tmp_path):
    router = Router(tmp_path / "db.sqlite3", tmp_path)
    save(router, "project", model="onnx", model_dir=str(tmp_path / "missing"))
    assert router.model_check() == {
        "status": "unavailable",
        "model": "onnx",
        "backend": None,
        "dimension": None,
        "fallback": "model_missing",
        "revision": router.config()["revision"],
    }


@pytest.mark.parametrize(
    ("details", "reason"),
    [
        ({"fallback": "timeout"}, "timeout"),
        ({"fallback": "unbounded private diagnostics"}, "inference_error"),
        (
            {"model": "minilm", "backend": "onnxruntime-cpu", "dimension": 100000000},
            "invalid_output",
        ),
    ],
)
def test_model_check_returns_bounded_fallback(tmp_path, monkeypatch, details, reason):
    router = Router(tmp_path / "db.sqlite3", tmp_path)
    monkeypatch.setattr(embeddings, "semantic_search", lambda *args: ([("sample", 0.9)], details))
    assert router.model_check() == {
        "status": "unavailable",
        "model": "minilm",
        "backend": None,
        "dimension": None,
        "fallback": reason,
        "revision": router.config()["revision"],
    }


@pytest.mark.parametrize(
    ("ranking", "reported_model"),
    [
        pytest.param([("sample", 0.9)], "e5", id="wrong-model"),
        pytest.param([("sample", float("nan"))], "minilm", id="nonfinite-score"),
        pytest.param([("sample", 1.1)], "minilm", id="out-of-range-score"),
        pytest.param([("sample", 0.9), ("sample", 0.3)], "minilm", id="extra-result"),
        pytest.param([("other", 0.9)], "minilm", id="wrong-result"),
    ],
)
def test_model_check_requires_one_valid_sample_score(
    tmp_path, monkeypatch, ranking, reported_model
):
    details = {"model": reported_model, "backend": "onnxruntime-cpu", "dimension": 384}
    monkeypatch.setattr(embeddings, "semantic_search", lambda *args: (ranking, details))
    result = Router(tmp_path / "db.sqlite3", tmp_path).model_check()
    assert result["status"] == "unavailable"
    assert result["fallback"] == "invalid_output"
