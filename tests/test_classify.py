import pytest

from skill_router.classify import suggest


@pytest.mark.parametrize(
    "description",
    [
        "Organize folders. Do not use for a spreadsheet or a PDF.",
        "Archive messages without editing a PDF.",
        "Curate examples, excluding unit tests.",
        "Read travel expenses. Excel files are handled separately.",
        "報銷核對，不需要產出試算表。",
        "整理實驗紀錄，報告 PDF 另行製作。",
        "整理檔名，不負責撰寫資料庫遷移腳本。",
        "Locate nearby venues with wheelchair accessibility.",
        "列出停車場附近的無障礙出入口。",
    ],
)
def test_excluded_topics_stay_out_of_rules_and_semantic_suggestions(description):
    decision = suggest("organizer", description)
    assert decision["reason"] == "excluded" and not decision["high"]
    assert decision["category"] == "" and not decision["aliases"] and not decision["tags"]


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("不用做簡報，但要整理會議紀錄。", "Documents/Minutes"),
        ("Not for PDF export, but it can clean CSV files.", "Data/Cleaning"),
        (
            "Review the site for WCAG issues. Building accessibility is out of scope.",
            "Development/Testing/Accessibility",
        ),
        ("建立試算表，不修改既有試算表。", "Documents/Spreadsheet"),
        ("Create a PDF without annotating the original PDF.", "Documents/PDF"),
        ("Not only for a slide deck.", "Documents/Presentation"),
        ("處理網頁無障礙入口網站", "Development/Testing/Accessibility"),
    ],
)
def test_positive_scope_remains_available(description, expected):
    decision = suggest("specialist", description)
    assert decision["category"] == expected and decision["reason"] == "description"


def test_negative_description_prevents_confident_name_match():
    assert suggest("pdf", "Do not use for PDF files.")["reason"] == "excluded"
    assert suggest("pdf", "Prepare a PDF. No spreadsheet output.")["high"]
