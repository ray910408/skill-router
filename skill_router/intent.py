"""Local bilingual cues and exclusions shared by all routing backends."""

import re

from .classify import READ_ONLY, TOPICS, normalize

# These cues apply even to skills still waiting for classification. They never
# change the user's labels or automatically assign new categories.
CUES = {
    "qa": (
        "檢查網頁",
        "檢查網站",
        "測試網站",
        "測網站",
        "網站走一遍",
        "測試站重播",
        "test the site",
        "test the website",
        "check the website",
        "check the site",
        "browser test",
        "in a browser",
        "in the browser",
        "test checkout",
        "walk through the site",
        "瀏覽器測試",
        "瀏覽器操作",
    ),
    "qa-only": ("只看網站", "網站健檢", "audit website", "audit the site"),
    "benchmark": (
        "壓力測試",
        "效能比較",
        "速度比較",
        "性能測試",
        "測速",
        "比較慢",
        "跑得慢",
        "跑分",
        "每秒處理量",
        "吞吐量",
        "回應時間",
        "回應速度",
        "響應時間",
        "比較快",
        "load testing",
        "stress test",
        "measure performance",
        "benchmarking",
        "response time",
        "response times",
        "throughput",
        "requests per second",
    ),
    "code-review": (
        "審查程式碼",
        "程式碼檢查",
        "審查 pr",
        "看一下 pr",
        "合併請求",
        "程式差異",
        "review the code",
        "review the pr",
        "review this pr",
        "review this diff",
        "review the diff",
        "review the proposed patch",
        "review the patch",
        "review this patch",
        "inspect the attached patch",
        "review a pull request",
    ),
    "api-design": (
        "設計一個 api",
        "設計 rest",
        "design an api",
        "design a rest",
        "api 規格",
        "openapi",
        "介面契約",
        "請求介面",
        "api 契約",
        "api contract",
        "api specification",
        "rest api",
        "api schema",
    ),
    "diagnosing-bugs": (
        "偵錯",
        "排查",
        "找 bug",
        "找出根因",
        "debug",
        "diagnose",
        "troubleshoot",
        "stack trace",
        "根因",
        "錯誤原因",
        "追查",
        "當機原因",
        "呼叫堆疊",
        "閃退",
        "crash log",
        "minimal reproduction",
    ),
    "presentations": ("幻燈片", "ppt", "powerpoint", "slide deck", "投影片", "簡報"),
    "documents": (
        "文書檔",
        "word 檔",
        "word檔",
        "word文件",
        "word 公文",
        "word 文稿",
        "word contract",
        "word template",
        "word file",
        "word documents",
        "docx",
    ),
    "imagegen": (
        "做一張圖",
        "生圖",
        "生成圖",
        "畫一張",
        "插畫",
        "橫幅圖",
        "去背",
        "移除背景",
        "generate an image",
        "draw a",
        "illustration",
        "remove the background",
        "remove its background",
        "background removal",
        "transparent png",
    ),
    "spreadsheets": ("試算表", "報表公式", "活頁簿", "excel", "xlsx", "spreadsheet", "workbook"),
    "csv-cleanup": ("tsv", "tab-separated", "逗號分隔", "分隔值"),
    "database-migrations": ("資料庫結構", "資料表新增", "rollback sql", "schema change"),
    "audio-transcription": ("打成逐字稿", "逐字寫下", "音訊轉文字", "speech-to-text"),
    "subtitle-translation": ("webvtt", "caption file"),
}
for topic in TOPICS:
    head = topic.names[0]
    CUES[head] = (*CUES.get(head, ()), *topic.phrases)

NEGATIVE = re.compile(
    r"(?:不用|不必|無需|不要|不需要|(?<![特識區差個辨])別|免了|取消|略過|跳過|不做|不查|"
    r"不產生|不輸出|不做成|排除|"
    r"\b(?:no|not|never|omit|skip|cancel|exclude|excluding|without|don't|do not)\b)"
)
_BOUNDARY = re.compile(
    r"[,。.;!?\n、]|接著|然後|再來|最後|之後|接下來|\b(?:then|next|finally|and|but)\b"
)
_EXPLAIN = re.compile(
    r"(?:^|[,。.;!?])\s*(?:(?:請|幫我|可以|簡單|我)?(?:解釋|說明.{0,32}(?:意思|是什麼|不同|差別)|"
    r"只想知道|什麼是|何謂)|(?:please )?(?:what (?:is|are|does)|explain|define)\b)|"
    r"是什麼意思|什麼叫|是什麼\??$|這個詞|的意思|不用執行|不使用技能|不要用技能|"
    r"別呼叫|不要呼叫|no skills?\b"
)
_NEXT_TASK = re.compile(r"[,。.?!;]\s*(?:接著|然後|再來|接下來|最後|then\b|next\b|finally\b)")
_REPAIR = re.compile(
    r"修好|修復|順便修|順手修|修正|修掉|修理|"
    r"(?<!a )(?<!the )\b(?:fix|repair|correct)\b|\bpatch (?:any|broken|the|all|it)\b"
)
_OTHER_TARGET = re.compile(
    r"\s*(?:(?:the|this|a|my|our|these)\s+|這份|這個|原本的)?"
    r"(?:pdf|docx?|word|slides?|pptx?|xlsx?|excel|csv|spreadsheet|文件|投影片|報表|簡報|試算表)"
)
_QA_COMMAND = re.compile(r"(?:\$|(?<!\S)/)(?:[\w-]+:)?qa(?![\w-])", re.ASCII)
_WEB = re.compile(r"網站|網頁|瀏覽器|測試站|\b(?:website|site|web ?page|browser|checkout)\b")
_WALK = re.compile(
    r"走一遍|走訪|試用|重播|逐個點|實際跑|測一遍|實測|操作流程|"
    r"\b(?:inspect|walk through|click through|exercise|test|check)\b"
)
_INPUT = re.compile(
    r"(?:保留(?:原有|原本|現有)?|已(?:有|經)?(?:清理|整理|處理)好的?|"
    r"\b(?:leave the existing|already cleaned|already processed))\s*$"
)


def _position(query: str, key: str) -> int | None:
    if not key or key not in query:
        return None
    left = r"(?<![a-z0-9_-])" if key[0].isascii() and key[0].isalnum() else ""
    right = r"(?![a-z0-9_-])" if key[-1].isascii() and key[-1].isalnum() else ""
    match = re.search(left + re.escape(key) + right, query)
    return match.start() if match else None


def _negative(query: str, position: int, phrase: str) -> bool:
    prefix = _BOUNDARY.split(query[:position])[-1]
    suffix = _BOUNDARY.split(query[position + len(phrase) :])[0]
    return bool(
        NEGATIVE.search(prefix[-28:])
        or _INPUT.search(prefix)
        or re.match(r"\s*(?:先)?(?:不用|免了|取消|不必|就好不用做)", suffix)
    )


def signals(query: str, items: list[dict], explicit=None) -> tuple[dict, dict, bool]:
    """Keep exclusions out of lexical, vector and remote selection alike."""
    read_only = any(term in query for term in READ_ONLY)
    if _EXPLAIN.search(query) and not explicit:
        # A follow-up action can share a prompt with a definition question.
        parts = _NEXT_TASK.split(query, maxsplit=1)
        if len(parts) == 1 or not _EXPLAIN.search(parts[0]):
            return {}, {}, True
        query = parts[1]
    named = query == "qa" or any(
        not _negative(query, m.start(), m[0]) for m in _QA_COMMAND.finditer(query)
    )
    repair = not read_only and any(
        not _negative(query, m.start(), m[0]) and not _OTHER_TARGET.match(query[m.end() :])
        for m in _REPAIR.finditer(query)
    )
    web = _WEB.search(query)
    walkthrough = web and (read_only or repair or _WALK.search(query))
    blocked = {}
    evidence = {}
    for item in items:
        name = normalize(item["name"])
        short = name.split(":")[-1]
        key = item["id"]
        if short == "qa":
            # A website check alone does not authorize edits. Preserve explicit
            # version selection unless it conflicts with a read-only restriction.
            if read_only:
                blocked[key] = "negated_or_read_only"
                continue
            if not (repair or named or explicit == key):
                blocked[key] = "repair_not_requested"
        if short == "qa-only" and (repair or (named and not read_only)) and explicit != key:
            blocked[key] = "negated_or_read_only"
            continue
        phrases = {name, short, *CUES.get(short, ()), *item["aliases"]}
        if short == "qa-only":
            phrases.difference_update(READ_ONLY)
            phrases.update(CUES["qa"])
        if short in ("qa", "qa-only") and walkthrough:
            phrases.add(web[0])
        hits = []
        for phrase in phrases:
            pos = _position(query, phrase)
            if pos is None:
                continue
            if _negative(query, pos, phrase):
                blocked[key] = "negated_or_read_only"
                continue
            is_name = phrase == short or phrase == name
            hits.append((pos, -len(phrase), "name" if is_name else "alias"))
        if hits and key not in blocked:
            evidence[key] = min(hits)
    return evidence, blocked, False
