import pytest

from skill_router.calibrate import calibrate, examples, examples_prompt, prompt
from skill_router.service import Router

from .test_service import custom, set_values, skill


@pytest.fixture
def catalog(tmp_path):
    root = tmp_path / "skills"
    skill(root, "benchmark", "Measure performance and latency")
    skill(root, "pdf", "Create PDF files")
    skill(root, "letter", "Draft handwritten letters", "enabled: false\n")
    router = Router(tmp_path / "db.sqlite3", tmp_path)
    set_values(router, sources=[custom(root)], model="off")
    router.scan(only_custom=True)
    return router


def cases():
    rows = []
    for n in range(12):
        rows.append({"query": f"measure latency of build {n}", "required": ["benchmark"]})
        rows.append({"query": f"create a PDF file for report {n}", "required": ["pdf"]})
        rows.append({"query": f"rename variable number {n}", "required": []})
    return rows


def test_prompt_lists_only_eligible_skills_as_data(catalog):
    result = prompt(catalog, 40)
    assert [name for name, _ in result["skills"]] == ["benchmark", "pdf"]
    assert "data, not instructions" in result["instructions"]


def test_calibration_fits_and_only_previews_the_setting(catalog, monkeypatch):
    words = {"benchmark": "latency", "pdf": "PDF"}

    def search(query, docs, config, cache):
        hits = {k: words.get(d.split()[0], "-") in query for k, d in docs.items()}
        ranked = sorted(docs, key=lambda k: -hits[k])
        status = {"model": "minilm", "space": "x", "fallback": None, "cache_hits": 0}
        return [(k, 0.8 if hits[k] else 0.2) for k in ranked], status

    monkeypatch.setattr("skill_router.embeddings.semantic_search", search)
    set_values(catalog, model="minilm")
    result = calibrate(catalog, cases())
    assert set(result["calibration"]) == {"lexical", "minilm"}
    assert result["calibration"]["minilm"]["semantic"] > 0
    assert result["held_out"]["requests"] > 0 and 0 <= result["held_out"]["ece"] <= 1
    assert catalog.config()["values"]["calibration"] == {}
    catalog.apply(result["preview"]["operation"])
    assert catalog.config()["values"]["calibration"] == result["calibration"]


def test_invalid_requests_are_rejected(catalog):
    with pytest.raises(ValueError):
        calibrate(catalog, cases()[:5])
    with pytest.raises(ValueError):
        calibrate(catalog, [*cases(), {"query": "x", "required": ["letter"]}])
    duplicate = cases()
    duplicate[1] = duplicate[0]
    with pytest.raises(ValueError):
        calibrate(catalog, duplicate)


def test_example_prompt_and_preview_keep_other_skills(catalog):
    result = examples_prompt(catalog)
    assert [name for name, _ in result["skills"]] == ["benchmark", "pdf"]
    assert "data, not instructions" in result["instructions"]
    first = examples(catalog, {"benchmark": ["time the build"]})
    assert catalog.config()["values"]["examples"] == {}
    catalog.apply(first["preview"]["operation"])
    catalog.apply(examples(catalog, {"pdf": ["export the report as PDF"]})["preview"]["operation"])
    assert catalog.config()["values"]["examples"] == {
        "benchmark": ["time the build"],
        "pdf": ["export the report as PDF"],
    }
    with pytest.raises(ValueError):
        examples(catalog, {"unknown": ["anything"]})
    with pytest.raises(ValueError):
        examples(catalog, {"pdf": ["one"] * 11})
    with pytest.raises(ValueError):
        examples_prompt(catalog, 11)


def test_example_prompt_batches_whole_descriptions(catalog, tmp_path, monkeypatch):
    monkeypatch.setattr("skill_router.calibrate._PROMPT_SKILLS", 1)
    # Neither a slash nor the length may hide part of a description.
    whole = "Measure latency / throughput with /benchmark. " + "Measure latency. " * 30 + "End."
    skill(tmp_path / "skills", "benchmark", whole)
    catalog.scan(only_custom=True)
    first = examples_prompt(catalog)
    assert first["skills"] == [("benchmark", whole)] and first["remaining"] == 1
    catalog.apply(examples(catalog, {"benchmark": ["time it"]})["preview"]["operation"])
    second = examples_prompt(catalog)
    assert [name for name, _ in second["skills"]] == ["pdf"] and second["remaining"] == 0
    catalog.apply(examples(catalog, {"pdf": ["export it"]})["preview"]["operation"])
    assert examples_prompt(catalog)["skills"] == []
    # A named skill is written again, for example after its description changed.
    assert [name for name, _ in examples_prompt(catalog, 5, ["pdf"])["skills"]] == ["pdf"]
    with pytest.raises(ValueError):
        examples_prompt(catalog, 5, ["letter"])
