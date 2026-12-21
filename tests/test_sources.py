import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from skill_router.sources import Source, check_policy, discover, from_codex, scan_source


def skill(root, name="sample", extra="", body="Instructions"):
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"---\nname: {name}\ndescription: A sample skill\n{extra}---\n{body}",
        encoding="utf-8",
    )
    return path


def test_discover_only_present_roots_and_keep_system_distinct(tmp_path):
    home = tmp_path / "user"
    project = tmp_path / "project"
    for agent in ("codex", "claude", "cursor", "agents"):
        skill(home / f".{agent}/skills")
    skill(home / ".codex/skills/.system", "bundled")
    skill(project / ".claude/skills")
    skill(project / ".agents/skills")
    skill(home / ".codex/plugins/cache/fake/skills", "inactive")
    sources = {s.key: s for s in discover(project, home)}
    assert set(sources) == {
        "codex",
        "codex-system",
        "claude",
        "cursor",
        "agents",
        "claude-project",
        "agents-project",
    }
    assert all(s.project == project for s in sources.values())
    assert sources["agents"].compatible == ("codex", "cursor")
    assert [r.name for r in scan_source(sources["codex"])[0]] == ["sample"]
    assert [r.name for r in scan_source(sources["codex-system"])[0]] == ["bundled"]


def test_same_physical_record_can_have_two_independent_sources(tmp_path):
    root = tmp_path / "技能 目錄"
    path = skill(root / "group", "測試", "metadata:\n  version: 1.2\n")
    raw = b"\xef\xbb\xbf" + path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    path.write_bytes(raw)
    skill(path.parent / "references", "example")
    source = Source("custom", root)
    (a,), errors = scan_source(source)
    assert not errors and a.name == "測試" and a.version == "1.2"
    assert not a.automatic
    assert a.fingerprint == hashlib.sha256(raw).hexdigest()
    (b,), _ = scan_source(replace(source, key="other", compatible=("claude",), policy="manual"))
    assert b.automatic and b.manual and b.enabled
    assert b.path == a.path == path and b.fingerprint == a.fingerprint
    assert b.source != a.source


def test_codex_implicit_invocation_policy_and_host_disable(tmp_path):
    home = tmp_path / "home"
    source_root = home / ".codex/skills"
    skill(source_root, "hidden")
    manual = skill(source_root, "manual", "requires: [python, git]\n")
    meta = manual.parent / "agents/openai.yaml"
    meta.parent.mkdir()
    meta.write_text(
        "policy:\n  allow_implicit_invocation: false\n"
        "dependencies:\n  tools:\n    - type: mcp\n      value: foo\n",
        encoding="utf-8",
    )
    skill(source_root / ".system", "builtin")
    (home / ".codex/config.toml").write_text(
        f"[[skills.config]]\npath = '{source_root / 'hidden' / 'SKILL.md'}'\n"
        "enabled = false\n[skills.bundled]\nenabled = false\n",
        encoding="utf-8",
    )
    records = {r.name: r for s in discover(tmp_path, home) for r in scan_source(s)[0]}
    assert not records["hidden"].enabled and not records["hidden"].manual
    assert not records["builtin"].enabled
    assert records["manual"].manual and not records["manual"].automatic
    assert records["manual"].requires == ("python", "git", "foo")


def test_claude_invocation_and_project_overrides(tmp_path):
    project, home = tmp_path / "project", tmp_path / "home"
    root = home / ".claude/skills"
    skill(root, "hidden")
    skill(root, "explicit", "disable-model-invocation: true\n")
    skill(root, "background", "user-invocable: false\nallowed-tools: Read Write\n")
    skill(root, "override")
    bare = skill(root, "no-header")
    bare.write_text("\n\nRead me\nFull body", encoding="utf-8")
    (project / ".claude").mkdir(parents=True)
    (project / ".claude/settings.local.json").write_text(
        json.dumps({"skillOverrides": {"hidden": "off", "override": "user-invocable-only"}}),
        encoding="utf-8",
    )
    (source,) = discover(project, home)
    records, errors = scan_source(source)
    assert not errors
    by_name = {r.name: r for r in records}
    assert not by_name["explicit"].automatic and by_name["explicit"].manual
    assert by_name["background"].automatic and not by_name["background"].manual
    assert not by_name["background"].requires
    assert not by_name["hidden"].enabled
    assert not by_name["override"].automatic and by_name["override"].manual
    assert by_name["no-header"].description == "Read me"
    assert not any(r.enabled for r in scan_source(replace(source, enabled=False))[0])


@pytest.mark.parametrize(
    "bad",
    [
        b"\xff",
        b"---\nprivate marker\n",
        b"---\nname: valid\ndescription: [\n---\n",
        b"---\nname: a\nname: another\ndescription: hidden\n---\n",
        b"---\nname: &alias test\ndescription: *alias\n---\n",
        b"---\nname: good\ndescription: hidden\ndisable-model-invocation: maybe\n---\n",
        b"---\nname: okay\ndescription: private marker\nmetadata: []\n---\n",
    ],
)
def test_bad_metadata_is_isolated_without_exposing_contents(tmp_path, bad):
    skill(tmp_path, "good")
    skill(tmp_path, "bad").write_bytes(bad)
    records, errors = scan_source(Source("extra", tmp_path))
    assert [r.name for r in records] == ["good"]
    assert len(errors) == 1 and "bad" in errors[0]
    assert "private marker" not in errors[0] and str(tmp_path) not in errors[0]


def test_invalid_host_settings_do_not_expand_permissions(tmp_path):
    root = tmp_path / ".claude/skills"
    skill(root)
    (root.parent / "settings.json").write_text("{broken", encoding="utf-8")
    records, errors = scan_source(Source("claude", root, "claude"))
    assert not records and errors


def test_bad_sidecar_is_not_treated_as_automatic(tmp_path):
    bad = skill(tmp_path)
    (bad.parent / "agents").mkdir()
    (bad.parent / "agents/openai.yaml").write_text("policy: [", encoding="utf-8")
    assert not scan_source(Source("codex", tmp_path, "codex"))[0]


def test_directory_redirection_does_not_scan_outside_source(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    skill(outside, "external")
    root = tmp_path / "root"
    skill(root, "local")
    link = root / "link"
    if os.name == "nt":
        import _winapi

        try:
            _winapi.CreateJunction(str(outside), str(link))
        except PermissionError:
            # Restricted Windows builds cannot create junctions. Simulate the stat
            # result on a populated directory so we still exercise both guards.
            skill(link, "external")
            monkeypatch.setattr(Path, "is_junction", lambda self: self == link)
            assert [r.name for r in scan_source(Source("extra", root))[0]] == ["local"]
            assert not scan_source(Source("linked", link))[0]
            return
    else:
        link.symlink_to(outside, target_is_directory=True)
    try:
        records, _ = scan_source(Source("extra", root))
        assert [r.name for r in records] == ["local"]
        assert not scan_source(Source("linked", link))[0]
    finally:
        # Only detach this test's link. Never recurse into its target.
        if link.is_junction():
            link.rmdir()
        else:
            link.unlink()
    assert (outside / "external/SKILL.md").is_file()


def test_from_codex_imports_app_server_whitelist_only(tmp_path):
    user = skill(tmp_path / "user/skills")
    project = tmp_path / "project"
    repo = skill(project / ".agents/skills", body="project")
    plugin = skill(tmp_path / "plugins/cache/demo/live/skills", body="active")
    skill(tmp_path / "plugins/cache/demo/stale/skills", body="stale")
    rows = [
        {"path": str(user), "scope": "user", "enabled": False, "pluginId": None},
        {"path": str(repo), "scope": "repo", "enabled": True},
        {
            "path": str(plugin),
            "scope": "user",
            "enabled": True,
            "pluginId": "demo",
            "dependencies": {"tools": [{"type": "mcp", "value": "example"}]},
        },
    ]
    records, errors = from_codex(rows, project)
    assert not errors
    assert [r.source.key for r in records] == ["codex", "codex-project", "codex-plugin:demo"]
    assert all(r.source.project == project for r in records)
    assert not records[0].enabled and not records[0].manual
    assert records[1].enabled and records[1].automatic
    assert records[2].requires == ("example",)
    assert len({r.fingerprint for r in records}) == 3


def test_from_codex_rejects_malformed_entries(tmp_path):
    skill(tmp_path)
    rows = [
        None,
        {},
        {"scope": "repo", "enabled": True, "path": "relative/SKILL.md"},
        {"scope": "repo", "enabled": True, "path": str(tmp_path / "secret.txt")},
        {"scope": "repo", "enabled": "false", "path": str(tmp_path / "sample/SKILL.md")},
        {"scope": "repo", "enabled": True, "path": str(tmp_path / "sample/../sample/SKILL.md")},
    ]
    records, errors = from_codex(rows, tmp_path)
    assert not records and len(errors) == len(rows)


@pytest.mark.parametrize(
    "policy, expected",
    [
        (None, True),
        ({"allowImplicitInvocation": False}, False),
        ({"allow_implicit_invocation": False}, False),
        ({"allowImplicitInvocation": True, "allow_implicit_invocation": False}, False),
    ],
)
def test_from_codex_policy(tmp_path, policy, expected):
    path = skill(tmp_path)
    row = {"path": str(path), "enabled": True, "scope": "user", "policy": policy}
    (record,), errors = from_codex([row], tmp_path)
    assert not errors and record.manual and record.automatic is expected


def test_shared_roots_respect_current_user_settings_on_refresh(tmp_path):
    project, home = tmp_path / "project", tmp_path / "home"
    local = skill(project / ".agents/skills", "local")
    personal = skill(home / ".agents/skills", "personal")
    sources = discover(project, home)
    before = [r for s in sources for r in scan_source(s)[0]]
    assert len(before) == 2 and all(r.automatic for r in before)
    settings = home / ".codex/config.toml"
    settings.parent.mkdir()
    settings.write_text(
        f"[[skills.config]]\npath = '{local}'\nenabled = false\n"
        "[[skills.config]]\npath = '~/.agents/skills/personal'\nenabled = false\n",
        encoding="utf-8",
    )
    after = [check_policy(r.source, r.path) for r in before]
    assert {r.path for r in after} == {local, personal}
    assert not any(r.enabled for r in after)
    assert not any(r.enabled for s in sources for r in scan_source(s)[0])


def test_policy_refresh_checks_boundary_and_sidecar_independently(tmp_path):
    source = Source("custom", tmp_path / "tools", compatible=("codex",))
    path = skill(source.root)
    first = check_policy(source, path)
    assert first.automatic
    sidecar = path.parent / "agents/openai.yaml"
    sidecar.parent.mkdir()
    sidecar.write_text("policy:\n  allow_implicit_invocation: false\n", encoding="utf-8")
    after = check_policy(source, path)
    assert after.fingerprint == first.fingerprint
    assert after.manual and not after.automatic
    for invalid in (skill(tmp_path / "outside"), tmp_path / "absent", sidecar):
        with pytest.raises(ValueError, match="cannot validate"):
            check_policy(source, invalid)


@pytest.mark.parametrize(
    ("extra", "effect", "tools"),
    [
        ("effect: read-only\n", "read-only", ()),
        ("metadata:\n  effect: modifying\n", "modifying", ()),
        ("effect: modifying\nmetadata:\n  effect: read-only\n", "modifying", ()),
        ("effect: Read-Only\n", None, ()),
        ("effect:\n  value: read-only\n", None, ()),
        ("allowed-tools: Read, Grep Glob\n", None, ("Read", "Grep", "Glob")),
        (
            "allowed-tools: Bash(git add:*), Bash(git diff, git log) Edit\n",
            None,
            ("Bash(git add:*)", "Bash(git diff, git log)", "Edit"),
        ),
        ("allowed-tools:\n  - Read\n  - ' WebFetch '\n", None, ("Read", "WebFetch")),
        ("allowed-tools:\n  - Read\n  - Write: yes\n", None, ()),
    ],
)
def test_declared_effect_and_allowed_tools_metadata(tmp_path, extra, effect, tools):
    skill(tmp_path, extra=extra)
    (record,), errors = scan_source(Source("custom:test", tmp_path))
    assert not errors
    assert record.effect == effect and record.tools == tools
