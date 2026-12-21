"""Exercise the browser boundary against an isolated project and the real SQLite store."""

import json
from pathlib import Path

import pytest

from skill_router.service import Router

TestClient = pytest.importorskip("fastapi.testclient").TestClient
create_app = pytest.importorskip("skill_router.dashboard").create_app

ORIGIN = "http://127.0.0.1:8765"
TOKEN = "isolated-test-only"


@pytest.fixture
def router(tmp_path):
    root = tmp_path / "local skills"
    for name in ["benchmark", "pdf", "manual", "unknown", "review-test"]:
        folder = root / name
        folder.mkdir(parents=True)
        policy = "disable-model-invocation: true\n" if name == "manual" else ""
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Test {name}\n{policy}---\n"
            "<img src='https://invalid.test'>\n<script>untrusted()</script>",
            encoding="utf-8",
        )
    r = Router(tmp_path / "local.sqlite", tmp_path, allow_external=True)
    sources = [{"key": "custom:test", "root": str(root), "compatible": ["codex"]}]
    batch = r.preview([{"action": "config", "values": {"sources": sources, "model": "off"}}])
    r.apply(batch["operation"])
    r.scan(only_custom=True)
    return r


def browser(app, ip="127.0.0.1"):
    return TestClient(app, base_url=ORIGIN, client=(ip, 34001), headers={"Origin": ORIGIN})


def authorize(client):
    response = client.post("/api/session", json={"token": TOKEN})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


@pytest.fixture
def post(router):
    with browser(create_app(router, TOKEN, 8765)) as client:
        authorize(client)

        def request(action, **data):
            return client.post(
                "/api/" + action,
                json={"project": str(router.project), "agent": router.agent, **data},
            )

        yield request


def test_local_only_and_origin(router):
    app = create_app(router, TOKEN, 8765)
    with browser(app, ip="192.0.2.1") as client:
        assert client.get("/").status_code == 403
    with browser(app) as client:
        assert client.get("/", headers={"Host": "example.org"}).status_code == 403
        assert client.get("/", headers={"Origin": "null"}).status_code == 403
        assert client.post("/api/session", content="{}").status_code == 415
        assert (
            client.post(
                "/api/session", headers={"Origin": "http://127.0.0.1:3000"}, json={"token": TOKEN}
            ).status_code
            == 403
        )
        del client.headers["origin"]
        assert client.post("/api/session", json={"token": TOKEN}).status_code == 403


def test_once_only_cookie_and_csrf(router):
    with browser(create_app(router, TOKEN, 8765)) as client:
        assert client.post("/api/context", json={}).status_code == 401
        assert client.post("/api/session", json={"token": "wrong"}).status_code == 401
        authorize(client)
        assert client.post("/api/session", json={"token": TOKEN}).status_code == 401
        assert client.post("/api/context", json={}).json()["agent"] == "codex"
        assert (
            client.post("/api/context", json={}, headers={"X-CSRF-Token": "other"}).status_code
            == 401
        )
        client.cookies.clear()
        assert client.post("/api/context", json={}).status_code == 401


def test_pages_and_assets_are_local(router):
    with browser(create_app(router, TOKEN, 8765)) as client:
        response = client.get("/")
        assert TOKEN not in response.text
        assert 'href="/static/mark.svg"' in response.text
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        authorize(client)
        for page in ("library", "review", "simulate", "settings", "benchmark"):
            response = client.get("/" + page)
            assert response.status_code == 200
            assert 'lang="zh-Hant"' in response.text
            assert 'aria-current="page"' in response.text
            assert 'href="/static/mark.svg"' in response.text
            assert 'src="https:' not in response.text
            assert TOKEN not in response.text
            assert str(router.database) not in response.text
        for file in (
            "app.js",
            "unlock.js",
            "controls.js",
            "catalog.js",
            "ui.js",
            "style.css",
            "mark.svg",
        ):
            response = client.get("/static/" + file)
            assert response.status_code == 200
            assert "innerHTML" not in response.text
            assert "eval(" not in response.text
        assert client.get("/openapi.json").status_code == 404
        assert client.get("/static/%2e%2e/templates/shell.html").status_code == 404


def test_malformed_and_oversized_requests(router):
    with browser(create_app(router, TOKEN, 8765)) as client:
        authorize(client)
        assert client.post("/api/context", json=["abc"]).status_code == 400
        assert client.post("/api/context", json={"s": "x" * 524288}).status_code == 413
        assert (
            client.post(
                "/api/preview", content=b"{", headers={"Content-Type": "application/json"}
            ).status_code
            == 400
        )


def review(post, **change):
    batch = post("preview", changes=[change], revision=post("config").json()["revision"]).json()
    assert post("apply", operation=batch["operation"]).status_code == 200
    return batch


def test_search_views_and_versioned_read(router, post):
    assert post("context").json()["projects"] == [str(router.project)]
    (benchmark,) = post("search", query="benchmark").json()["items"]
    category = "Development/Testing/Performance"
    review(post, id=benchmark["id"], action="edit", category=category, add=["performance"])
    data = post(
        "search", query="bench", category="Development", source="custom:test", tag="performance"
    ).json()
    assert data["total"] == 1
    assert data["items"][0]["name"] == "benchmark"
    (item,) = post("search", query="manual").json()["items"]
    assert "not_automatic" in item["unavailable"]
    args = {"id": item["id"], "fingerprint": item["fingerprint"]}
    result = post("read", **args)
    assert result.headers["content-type"].startswith("application/json")
    assert "<script>untrusted()" in result.json()["content"]
    assert post("read", path=str(router.database)).status_code == 400
    assert post("read", agent="cursor", **args).status_code == 409
    assert post("search", project=str(router.project.parent)).status_code == 400
    assert post("search", offset=-1).status_code == 400
    Path(item["path"]).write_text(result.json()["content"] + "\nmodified", encoding="utf-8")
    assert post("read", **args).status_code == 409


def test_dashboard_preview_cannot_apply_other_client_operation(router, post):
    pending = post("search", pending=True).json()
    updates = [{"id": item["id"], "action": "skip"} for item in pending["items"]]
    foreign = router.preview(updates)["operation"]
    assert post("apply", operation=foreign).status_code == 403
    preview = post("preview", changes=updates, revision=pending["revision"]).json()
    op = preview["operation"]
    assert post("apply", operation=op, agent="cursor").status_code == 403
    router.apply(foreign)
    assert post("apply", operation=op).status_code == 409
    assert not post("inspect", operation=op).json()["applied"]
    assert post("preview", changes=updates, revision=pending["revision"]).status_code == 409


def test_batch_edit_accept_skip_and_undo(router, post):
    old = post("search", pending=True).json()
    assert len(old["items"]) >= 3
    a, b, c = old["items"][:3]
    updates = [
        {"id": a["id"], "action": "edit", "category": "文件/審核", "add": ["修訂"]},
        {"id": b["id"], "action": "accept"},
        {"id": c["id"], "action": "skip"},
    ]
    preview = post("preview", changes=updates, revision=old["revision"]).json()
    assert len(preview["changes"]) == 3
    assert router.search(pending=True)["total"] == old["total"]
    op = preview["operation"]
    applied = post("apply", operation=op).json()
    assert applied["applied"]
    assert post("apply", operation=op).status_code == 403
    assert router.search(category="文件")["total"] == 1
    undo = post("preview", undo=op, revision=applied["result"]).json()
    assert undo["undo_of"] == op
    assert post("apply", operation=undo["operation"]).status_code == 200
    assert router.search(pending=True)["total"] == old["total"]


@pytest.mark.parametrize("key", ["sources", "model_dir", "ollama_port", "allow_external", "token"])
def test_no_arbitrary_sources_or_execution_options(post, key):
    cfg = post("config").json()
    change = {"action": "config", "values": {key: None}}
    assert post("preview", changes=[change], revision=cfg["revision"]).status_code == 400


def test_restricted_source_disabling_and_config(router, post):
    rev = router.config()["revision"]
    foreign = router.preview([{"action": "config", "values": {"model_dir": str(router.project)}}])
    router.apply(foreign["operation"])
    assert post("preview", undo=foreign["operation"], revision=rev).status_code == 400
    for change in [
        {
            "action": "config",
            "scope": "project",
            "values": {"mode": "jev", "privacy": "full", "policies": {"custom:test": "manual"}},
        },
        {"action": "disable_source", "key": "custom:test"},
    ]:
        batch = post("preview", changes=[change], revision=router.config()["revision"]).json()
        assert post("apply", operation=batch["operation"]).status_code == 200
    assert not router.config()["values"]["sources"][0]["enabled"]
    assert router.config()["values"]["privacy"] == "full"
    assert all("disabled" in item["unavailable"] for item in router.search()["items"])


def test_catalog_effect_edit_clear_and_undo(router, post):
    def find():
        items = post("search", query="review-test").json()["items"]
        return next(i for i in items if i["name"] == "review-test")

    item = find()
    assert item["effect"] is None and item["declared_effect"] is None
    edited = review(post, id=item["id"], action="edit", effect="modifying")
    (diff,) = edited["changes"]
    assert (diff["before"]["effect"], diff["after"]["effect"]) == (None, "modifying")
    assert find()["effect"] == "modifying"
    cleared = review(post, id=item["id"], action="edit", clear_effect=True)
    assert cleared["changes"][0]["after"]["effect"] is None
    bad = {"id": item["id"], "action": "edit", "effect": "unsafe"}
    assert (
        post("preview", changes=[bad], revision=post("config").json()["revision"]).status_code
        == 400
    )
    undo = post("preview", undo=cleared["operation"], revision=post("config").json()["revision"])
    assert undo.json()["changes"][0]["after"]["effect"] == "modifying"
    assert post("apply", operation=undo.json()["operation"]).status_code == 200
    assert find()["effect"] == "modifying"


def test_classification_selector_allows_manual_review_with_preview_and_undo(post):
    initial = post("config").json()
    assert initial["values"]["classification"] == "semantic"
    change = {"action": "config", "values": {"classification": "manual"}}
    preview = post("preview", changes=[change], revision=initial["revision"]).json()
    assert post("config").json() == initial
    assert post("apply", operation=preview["operation"]).status_code == 200
    selected = post("config").json()
    assert selected["values"]["classification"] == "manual"
    assert selected["values"]["model"] == "off"
    undo = post("preview", undo=preview["operation"], revision=selected["revision"]).json()
    assert post("apply", operation=undo["operation"]).status_code == 200
    assert post("config").json()["values"]["classification"] == "semantic"
    rules = {"action": "config", "values": {"classification": "rules"}}
    revision = post("config").json()["revision"]
    assert post("preview", changes=[rules], revision=revision).status_code == 400


def test_model_check_only_uses_saved_local_settings(router, post):
    result = post("model-check").json()
    assert result["status"] == "disabled" and result["model"] == "off"
    assert result["revision"] == router.config()["revision"]
    for key in ("model", "model_dir", "ollama_port", "allow_external", "query", "timeout"):
        assert post("model-check", **{key: "unexpected"}).status_code == 400


def test_model_check_rejects_stale_settings(router, post, monkeypatch):
    def check(context):
        assert not context.allow_external
        before = context.config()["revision"]
        op = router.preview([{"action": "config", "values": {"model": "e5"}}])
        router.apply(op["operation"])
        return {"status": "disabled", "revision": before}

    monkeypatch.setattr(Router, "model_check", check)
    assert post("model-check").status_code == 409


def test_simulation_and_benchmark_are_read_only(router, post, monkeypatch):
    original = Router.recall
    calls = []

    def recall(self, query, **kwargs):
        calls.append((self.allow_external, kwargs))
        return original(self, query, **kwargs)

    monkeypatch.setattr(Router, "recall", recall)
    before = router.database.read_bytes()
    data = post(
        "route",
        query="壓測，輸出 PDF",
        mode="jev",
        privacy="full",
        model="off",
        role="replace",
        allow_external=True,
    ).json()
    assert data["requests"] == 0 and data["role"] == "replace"
    assert data["items"] and set(data["shortlist"]) <= {i["id"] for i in data["items"]}
    assert not {"steps", "kind", "candidates"} & set(data)
    assert calls == [(False, {"mode": "jev", "privacy": "full", "model": "off", "role": "replace"})]
    assert router.database.read_bytes() == before
    assert "壓測，輸出 PDF".encode() not in router.database.read_bytes()
    assert post("route", query="x", privacy="minimal").status_code == 400
    assert post("benchmark").json() == {}
    report = {"runs": [{"model": "off", "cases": 10, "failures": []}], "note": "local"}
    router.database.with_suffix(".benchmark.json").write_text(json.dumps(report), encoding="utf-8")
    assert post("benchmark").json() == report


def test_admin_can_clear_and_dashboard_can_undo(router, post):
    import asyncio

    from tests.test_mcp_server import call, connect

    data = post("search", query="benchmark").json()
    (item,) = data["items"]
    change = {"action": "edit", "id": item["id"], "clear_category": True}
    preview = post("preview", changes=[change], revision=data["revision"]).json()
    assert preview["changes"][0]["after"]["category"] == ""
    assert preview["changes"][0]["after"]["tags"] == item["tags"]

    async def clear():
        async with connect(router, admin=True) as session:
            result = await call(
                session, "preview_changes", changes=[change], revision=data["revision"]
            )
            assert result["changes"] == preview["changes"]
            return await call(session, "apply_changes", operation=result["operation"], confirm=True)

    applied = asyncio.run(clear())
    updated = post("search", query="benchmark").json()
    assert updated["items"][0]["category"] == ""
    undo = post("preview", undo=applied["operation"], revision=updated["revision"]).json()
    assert post("apply", operation=undo["operation"]).status_code == 200
    assert router.search("benchmark")["items"][0]["category"] == item["category"]


def test_cli_browser_mcp_race_and_recovery(router, post, capsys):
    import asyncio

    from skill_router.cli import main
    from tests.test_mcp_server import call, connect

    def pending():
        assert (
            main(["review", "list", "--project", str(router.project), "--db", str(router.database)])
            == 0
        )
        return json.loads(capsys.readouterr().out)

    report = pending()
    a, b = report["items"][:2]
    actions = [{"id": i["id"], "action": "accept"} for i in (a, b)]
    operation = post("preview", changes=actions, revision=report["revision"]).json()["operation"]

    async def edit():
        async with connect(router, admin=True) as session:
            result = await call(
                session, "preview_changes", changes=actions[:1], revision=report["revision"]
            )
            await call(session, "apply_changes", operation=result["operation"], confirm=True)

    asyncio.run(edit())
    assert post("apply", operation=operation).status_code == 409
    remaining = pending()
    ids = {i["id"] for i in remaining["items"]}
    assert a["id"] not in ids and b["id"] in ids
    fresh = post("preview", changes=actions[1:], revision=remaining["revision"]).json()
    assert post("apply", operation=fresh["operation"]).status_code == 200
    assert pending()["total"] == report["total"] - 2
    reverse = post("preview", undo=fresh["operation"], revision=pending()["revision"]).json()
    assert post("apply", operation=reverse["operation"]).status_code == 200
    assert pending()["total"] == report["total"] - 1
