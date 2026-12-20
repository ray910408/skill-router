"""Small, editable vocabulary for bilingual discovery. Scores are not probabilities."""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    category: str
    tags: tuple[str, ...]
    names: tuple[str, ...]
    phrases: tuple[str, ...]


TOPICS = (
    Topic(
        "Development/Testing/QA",
        ("browser", "test"),
        ("qa", "qa-only", "e2e-testing"),
        (
            "website testing",
            "test a website",
            "end-to-end",
            "browser testing",
            "網站檢查",
            "網站測試",
            "檢查網站",
            "功能測試",
        ),
    ),
    Topic(
        "Development/Testing/Performance",
        ("performance", "measurement"),
        ("benchmark", "load-test"),
        (
            "benchmark",
            "load test",
            "latency",
            "performance regression",
            "壓測",
            "負載測試",
            "效能測試",
            "變慢",
            "跑得比較慢",
        ),
    ),
    Topic(
        "Development/Review",
        ("code", "review"),
        ("code-review", "review"),
        ("review code", "code review", "pull request review", "程式碼審查", "檢查程式碼"),
    ),
    Topic(
        "Development/Debugging",
        ("code", "debug"),
        ("diagnosing-bugs", "systematic-debugging"),
        ("debugging", "diagnose bugs", "root cause", "除錯", "找出原因"),
    ),
    Topic(
        "Development/Design/API",
        ("api", "design"),
        ("api-design",),
        ("design api", "api design", "設計 api", "介面設計"),
    ),
    Topic(
        "Design/Web",
        ("web", "design"),
        ("frontend-design", "design-html", "ui-ux-pro-max"),
        ("web design", "landing page", "網頁設計", "設計網頁", "登陸頁"),
    ),
    Topic("Documents/PDF", ("document", "pdf"), ("pdf",), ("pdf", "可攜式文件")),
    Topic(
        "Documents/Spreadsheet",
        ("spreadsheet", "data"),
        ("spreadsheets", "xlsx"),
        ("excel", "spreadsheet", "xlsx", "試算表", "試算表格"),
    ),
    Topic(
        "Documents/Presentation",
        ("slides", "presentation"),
        ("presentations", "pptx"),
        ("slides", "slide deck", "presentation", "pptx", "投影片", "簡報"),
    ),
    Topic(
        "Documents/Text",
        ("document", "writing"),
        ("documents", "docx"),
        ("word document", "docx", "word 文件", "文書處理"),
    ),
    Topic(
        "Media/Images",
        ("image", "design"),
        ("imagegen",),
        ("generate images", "create an image", "生成圖片", "產圖", "畫圖"),
    ),
    Topic(
        "Media/Video",
        ("video",),
        ("remotion", "video-editing"),
        ("video editing", "edit video", "影片剪輯", "剪輯影片"),
    ),
    Topic(
        "Planning",
        ("planning",),
        ("plan", "writing-plans"),
        ("implementation plan", "project planning", "實作計畫", "專案規劃"),
    ),
    Topic(
        "Media/Subtitles",
        ("video", "translation"),
        ("subtitle-translation",),
        ("subtitle", "subtitles", "srt", "vtt", "字幕", "時間碼"),
    ),
    Topic(
        "Data/Cleaning",
        ("data", "csv"),
        ("csv-cleanup",),
        ("csv", "comma-separated", "清理資料", "資料清理"),
    ),
    Topic(
        "Media/Transcription",
        ("audio", "transcription"),
        ("audio-transcription",),
        ("transcribe", "audio transcription", "speech to text", "錄音", "轉成逐字稿", "聽打"),
    ),
    Topic(
        "Development/Release",
        ("release", "writing"),
        ("release-notes",),
        ("release notes", "changelog", "發行說明", "更新日誌", "版本說明", "更新公告"),
    ),
    Topic(
        "Data/Migration",
        ("database", "sql"),
        ("database-migrations",),
        (
            "sql migration",
            "schema migration",
            "database migration",
            "資料庫遷移",
            "遷移腳本",
            "資料表結構",
        ),
    ),
    Topic(
        "Development/Testing/Unit",
        ("code", "test"),
        ("unit-tests",),
        ("unit tests", "unit test", "unit testing", "單元測試", "單測"),
    ),
    Topic(
        "Development/Testing/Accessibility",
        ("web", "accessibility"),
        ("accessibility-audit",),
        ("accessibility", "wcag", "screen reader", "無障礙", "螢幕閱讀器", "鍵盤導覽"),
    ),
    Topic(
        "Documents/Minutes",
        ("meeting", "writing"),
        ("meeting-minutes",),
        (
            "meeting minutes",
            "action items",
            "meeting notes",
            "會議紀錄",
            "會議記錄",
            "會議摘要",
            "整理決議",
        ),
    ),
    Topic(
        "Development/Diagrams",
        ("diagrams", "mermaid"),
        ("mermaid-diagrams",),
        ("mermaid", "sequence diagram", "循序圖", "時序圖", "流程圖"),
    ),
)
READ_ONLY = (
    "只回報",
    "只看",
    "只檢查",
    "先別修",
    "不要修",
    "不修改",
    "不准改",
    "不要動",
    "不改",
    "不動程式",
    "只給意見",
    "只列問題",
    "read only",
    "report only",
    "don't fix",
    "do not fix",
    "without fixing",
    "不修",
    "別改",
    "別動",
    "不要改",
    "只找",
    "只列",
    "唯讀",
    "維持原狀",
    "修復建議",
    "修正建議",
    "read-only",
    "no fixes",
    "no changes",
    "no edits",
    "do not change",
    "without changing",
    "without modifying",
    "without edits",
    "without editing",
    "untouched",
    "how to fix",
    "how to repair",
    "suggest fixes",
    "propose fixes",
    "recommend changes",
    "without repairs",
    "no repairs",
)


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def contains(text: str, phrase: str) -> bool:
    if not phrase:
        return False
    left = r"(?<![a-z0-9])" if phrase[0].isascii() and phrase[0].isalnum() else ""
    right = r"(?![a-z0-9])" if phrase[-1].isascii() and phrase[-1].isalnum() else ""
    return bool(re.search(left + re.escape(phrase) + right, text))


def suggest(name: str, description: str) -> dict:
    short = normalize(name).split(":")[-1]
    text = normalize(description)
    ranked = []
    for topic in TOPICS:
        exact = short in topic.names
        matches = [phrase for phrase in topic.phrases if contains(text, phrase)]
        if exact or matches:
            ranked.append((exact, len(matches), topic, matches))
    if not ranked:
        return {"category": "", "tags": [], "aliases": [], "reason": "no_rule", "high": False}
    ranked.sort(key=lambda item: item[:2], reverse=True)
    exact, _, top, matches = ranked[0]
    # Exact, curated name rules only. Statistical suggestions require separate calibration.
    confident = exact and len(ranked) == 1
    return {
        "category": top.category,
        "tags": list(top.tags) + (["report"] if short == "qa-only" else []),
        "aliases": list(top.phrases) + (list(READ_ONLY) if short == "qa-only" else []),
        "reason": "conflict" if len(ranked) > 1 else "name" if exact else "description",
        "high": confident,
    }
