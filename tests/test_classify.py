import pytest

from skill_router.classify import EFFECTS, TOPICS, Topic, normalize, tool_effect


def test_taxonomy_is_data_with_one_prototype_per_category():
    categories = [topic.category for topic in TOPICS]
    assert len(categories) == len(set(categories)) == 22
    assert set(Topic.__dataclass_fields__) == {"category", "tags", "description"}
    for topic in TOPICS:
        assert topic.tags and topic.description.isascii() and len(topic.description) < 160
    assert set(EFFECTS) == {"read-only", "modifying"}


@pytest.mark.parametrize(
    ("tools", "expected"),
    [
        (["Read", "Grep", "Glob"], "read-only"),
        (["LS", "WebFetch", "WebSearch", "NotebookRead"], "read-only"),
        (["Read", "Edit"], "modifying"),
        (["Bash(git status:*)", "Write"], "modifying"),
        (["MultiEdit"], "modifying"),
        (["NotebookEdit", "Read"], "modifying"),
        (["Bash"], None),
        (["Read", "Bash(git diff:*)"], None),
        (["read"], None),
        ([], None),
    ],
)
def test_allowed_tools_decide_an_effect_only_when_the_host_tools_settle_it(tools, expected):
    assert tool_effect(tools) == expected


def test_normalize_folds_width_case_and_space():
    assert normalize("  ＰＤＦ\tTools ") == "pdf tools"
