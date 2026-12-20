"""Small, editable vocabulary for bilingual discovery. Scores are not probabilities."""

import re
import unicodedata
from dataclasses import dataclass

from .action_cues import CONTEXT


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


# Keep exclusions in the searchable description, but out of the evidence for a
# category. The same category can occur in both positive and negative clauses.
_CLAUSE = re.compile(r"[,.;:!?。]|\b(?:but|instead)\b|但是|而是|但(?=會|可|能|提供|支援|要)")
_EXCLUDE = re.compile(
    r"\b(?:not(?! only\b)|never|without|except|excluding|excludes|doesn't|don't|no|rather than)\b|"
    r"不(?:用|要|必|會|需|做|含|直接|負責|支援|提供|產生|處理|更動|修改|編輯|執行|使用|建立|撰寫|生成|進行|包括|"
    r"設計|審查|擬定|繪製|製作|檢查|測試|輸出|匯出|轉換|轉成|翻譯|整理|分析|新增|評估)|"
    r"無需|排除|避免|禁止|而非"
)
_DEFERRED = re.compile(
    r"(?:另行|另外|交由其他人|由別人)(?:處理|負責|製作|完成)|"
    r"\b(?:handled separately|out of scope|handled by (?:others|another))\b"
)
_PHYSICAL_ACCESS = re.compile(
    r"無障礙(?:入口(?!網站)|出入口|停車|車位|坡道|通道|電梯|廁所|座位)|"
    r"\b(?:wheelchair|building|venue) accessibility\b"
)


def _purpose(text: str) -> tuple[str, str]:
    included, excluded = [], []
    for clause in _CLAUSE.split(text):
        if _DEFERRED.search(clause):
            excluded.append(clause)
            continue
        if match := _EXCLUDE.search(clause):
            excluded.append(clause[match.start() :])
            clause = clause[: match.start()]
        for match in _PHYSICAL_ACCESS.finditer(clause):
            excluded.append(match[0])
        clause = _PHYSICAL_ACCESS.sub(" ", clause)
        included.append(clause)
    return ". ".join(included), ". ".join(excluded)


def suggest(name: str, description: str) -> dict:
    short = normalize(name).split(":")[-1]
    title = re.sub(r"[-_.]+", " ", short)
    text, exclusions = _purpose(normalize(description))
    ranked, secondary = [], []
    denied = False
    for topic in TOPICS:
        exact = short in topic.names
        matches = [phrase for phrase in topic.phrases if contains(text, phrase)]
        action = CONTEXT.get(topic.names[0])
        contextual = bool(action and action.search(text))
        if (
            not (matches or contextual)
            and exclusions
            and (
                any(contains(exclusions, p) for p in topic.phrases)
                or action
                and action.search(exclusions)
            )
        ):
            denied = True
            continue
        if exact or matches:
            ranked.append((exact, len(matches), topic, "name" if exact else "description"))
        elif contextual or any(" " in p and contains(title, p) for p in topic.phrases):
            secondary.append((False, int(contextual), topic, "context"))
    # Multiword names and action-object pairs are evidence for review only.
    # They cannot displace a direct rule or trigger smart auto-approval.
    if not ranked:
        ranked = secondary
    if not ranked:
        # Avoid having a model infer the excluded purpose from the same description.
        reason = "excluded" if denied else "no_rule"
        return {"category": "", "tags": [], "aliases": [], "reason": reason, "high": False}
    ranked.sort(key=lambda item: item[:2], reverse=True)
    exact, _, top, reason = ranked[0]
    # Exact, curated name rules only. Statistical suggestions require separate calibration.
    confident = exact and len(ranked) == 1
    return {
        "category": top.category,
        "tags": list(top.tags) + (["report"] if short == "qa-only" else []),
        "aliases": list(top.phrases) + (list(READ_ONLY) if short == "qa-only" else []),
        "reason": "conflict" if len(ranked) > 1 else reason,
        "high": confident,
    }
