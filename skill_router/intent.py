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
        "合併請求",
        "程式差異",
        "review the code",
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
    "documents": ("文書檔", "word documents", "docx"),
    "imagegen": (
        "做一張圖",
        "生圖",
        "生成圖",
        "插畫",
        "橫幅圖",
        "去背",
        "移除背景",
        "generate an image",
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

# Match an action with its object. Isolated words such as "word", "patch",
# "minutes" and "trace" often have unrelated everyday meanings.
_CONTEXT = {
    "documents": re.compile(
        r"(?<![a-z])word\s*(?:範本|範例|模板|報告|公文|文件|格式|合約|手冊|表單|文稿|檔案?|"
        r"(?:forms?|reports?|handbooks?|templates?|contracts?|guides?|files?)\b)"
    ),
    "presentations": re.compile(
        r"\b(?:speaker|presenter)\s+notes\b|\b(?:\d+|[a-z]+)[ -]slide (?:deck|briefing|talk)\b"
    ),
    "code-review": re.compile(
        r"\b(?:review|inspect|look over|check)\b[^,.]{0,42}\b(?:pr|pull request|diff|patch)\b|"
        r"(?:審|檢查|看一下|看看)(?:閱|查)?(?:這|那)?(?:一)?(?:個|份|次|支)?\s*(?:pr(?![a-z])|變更集)"
    ),
    "diagnosing-bugs": re.compile(
        r"\b(?:trace|isolate|investigate|reproduce|debug)\b[^.]{0,85}\b(?:logs?|crash|failure|bug|cause)\b|"
        r"\b(?:cause|failure|bug)\b[^.]{0,45}\b(?:trace|logs?|reproduction)\b|"
        r"(?:錯誤|異常|失敗|崩潰|當機).{0,24}(?:原因|重現|追蹤)"
    ),
    "unit-tests": re.compile(
        r"\b(?:write|add|create|extend|generate|cover)\b[^,.]{0,45}\b(?:pytest|jest|unittest|junit)\b|"
        r"(?:寫|補|增加).{0,12}(?:pytest|jest|junit)\b"
    ),
    "api-design": re.compile(
        r"(?:http|rest|api)\s*(?:介面|接口|契約|規格|規範|設計)|"
        r"\b(?:design|specify|define|draft)\b[^.]{0,48}\b(?:endpoints?|apis?|request schema)\b"
    ),
    "database-migrations": re.compile(
        r"\b(?:reversible|forward|rollback|database|schema|sql)\s+migrations?\b|"
        r"(?:資料表|資料庫).{0,32}(?:新增|加上|刪除|更改|變更).{0,20}(?:欄位|索引|約束)|"
        r"(?:升級|回復|回滾|還原).{0,20}sql\s*腳本"
    ),
    "imagegen": re.compile(
        r"\b(?:draw|paint|illustrate) (?:an?|the|my|our)\b(?![^.;]{0,60}\b(?:diagram|flowchart|mermaid)\b)|"
        r"畫一張(?![^,。;]{0,30}(?:流程圖|循序圖|關聯圖|mermaid))|"
        r"(?:相片|照片|商品照|圖片|人像).{0,40}(?:去除|修掉|移除|修圖|調色|裁切|換背景)"
    ),
    "meeting-minutes": re.compile(
        r"\b(?:draft|prepare|write|summarize)\s+(?:the |formal |meeting )?minutes\b|"
        r"(?<!hours )(?<!seconds )\b(?:into|as) (?:formal )?minutes\b(?= (?:with|that|and|for))"
    ),
}

NEGATIVE = re.compile(
    r"(?:不用|不必|無需|不要|不需要|(?<![特識區差個辨])別|免了|取消|略過|跳過|不做|不查|"
    r"不產生|不輸出|不做成|排除|不再|我(?:會|要|先)?自己(?:做|來|處理|負責)|"
    r"\b(?:no|not|never|omit|skip|cancel(?:led|ed)?|exclude|excluding|without|don't|do not)\b)"
)
_BOUNDARY = re.compile(
    r"[,。.;!?\n、]|接著|然後|再來|最後|之後|接下來|\b(?:then|next|finally|and|but)\b"
)
_EXPLAIN = re.compile(
    r"(?:^|[,。.;!?])\s*(?:(?:請|幫我|可以|簡單|我)?(?:解釋|說明.{0,32}(?:意思|是什麼|不同|差別)|"
    r"只想知道|什麼是|何謂)|(?:please )?(?:what (?:is|are|does)|explain|define)\b)|"
    r"是什麼意思|什麼叫|是什麼\??$|這個詞|的意思|不用執行|不使用技能|不要用技能|"
    r"別呼叫|不要呼叫|no skills?\b|(?:只把|只要把|只改).{0,55}(?:一句話|這句話|這個詞)"
)
_NEXT_TASK = re.compile(
    r"(?:[,。.?!;]\s*)?(?:接著|然後|再來|接下來|最後|再(?=[把做用請幫將替為針到產輸寫轉依製整查])|"
    r"\b(?:and then|then|afterwards|after that|finally)\b|(?<=\.)\s*next\b)[,\s]*"
)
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
_DECLINED = re.compile(
    r"^\s*[\x60”」]?\s*(?:的(?:部分|事|工作))?(?:也|就|都)?(?:先|暫時|已經|已)?"
    r"(?:不用|免了|取消|不必|不需要|不做|略過|跳過|我(?:先|會|要)?自己(?:做|來|處理|負責)|"
    r"(?:(?:has|have) been|is|are|was|were)\s+(?:cancell?ed|dropped|skipped|no longer (?:needed|required))\b)"
)
_LIST_END = re.compile(
    r"^\s*(?:and|or)\s+(?:(?:the|a|an)\s+)?[^,.;!?]{1,32}\s+(?:(?:has|have) been|are|were)"
    r"\s+(?:cancell?ed|dropped|skipped|no longer (?:needed|required))\b"
)
_NEGATED_LIST = re.compile(
    r"\b(?:no|skip|omit|cancel|exclude|without|do not|don't)\b[^,.!?;]{1,55}"
    r"\b(?:and|or)\s+(?:(?:the|a|an)\s+)?$"
)
_CANCEL_ALL = re.compile(
    r"(?:請|麻煩)?(?:全部取消|都不用了|不用做了|取消(?:全部|整個任務|所有步驟|剩下的步驟))"
    r"|(?:please )?(?:cancel|stop|drop|skip) (?:everything|all|all (?:remaining )?steps|"
    r"(?:the )?(?:(?:whole|entire) )?(?:plan|task))"
)


def unresolved_steps(query: str, positions: list[int]) -> list[tuple[int, str]]:
    """Consider unfilled steps only at explicit sequencing markers."""
    spans = []
    start = 0
    for boundary in _NEXT_TASK.finditer(query):
        if boundary.start() > start:
            spans.append((start, boundary.start()))
        if len(spans) >= 8:
            return []
        start = boundary.end()
    if not spans:
        return []
    spans.append((start, len(query)))
    pending = []
    for start, end in spans:
        if any(start <= pos < end for pos in positions):
            continue
        part = query[start:end].strip(" ,.;。")
        if len(part) >= 3 and not (NEGATIVE.search(part) or _EXPLAIN.search(part)):
            pending.append((start, part))
    return pending


def _positions(query: str, key: str):
    if not key or key not in query:
        return
    left = r"(?<![a-z0-9_-])" if key[0].isascii() and key[0].isalnum() else ""
    right = r"(?![a-z0-9_-])" if key[-1].isascii() and key[-1].isalnum() else ""
    for match in re.finditer(left + re.escape(key) + right, query):
        yield match.start()


def _negative(query: str, position: int, phrase: str) -> bool:
    before = query[max(0, position - 96) : position]
    prefix = _BOUNDARY.split(before)[-1]
    end = position + len(phrase)
    after = query[end : end + 96]
    suffix = _BOUNDARY.split(after, maxsplit=1)[0]
    return bool(
        NEGATIVE.search(prefix[-28:])
        or _INPUT.search(prefix)
        or _DECLINED.match(suffix)
        or _NEGATED_LIST.search(before)
        or _LIST_END.match(after)
    )


def signals(query: str, items: list[dict], explicit=None) -> tuple[dict, dict, bool]:
    """Keep exclusions out of lexical, vector and remote selection alike."""
    if _CANCEL_ALL.fullmatch(query.rstrip(" 。.!")):
        return {}, {item["id"]: "cancelled" for item in items}, True
    read_only = any(term in query for term in READ_ONLY)
    if _EXPLAIN.search(query) and not explicit:
        # A follow-up action can share a prompt with a definition question.
        parts = _NEXT_TASK.split(query, maxsplit=1)
        if len(parts) == 1 or not _EXPLAIN.search(parts[0]):
            return {}, {}, True
        # Keep offsets relative to the entire task for staged matching.
        query = parts[1].rjust(len(query))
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
        pattern = _CONTEXT.get(short)
        if pattern and (match := pattern.search(query)):
            if _negative(query, match.start(), match[0]):
                blocked[key] = "negated_or_read_only"
            else:
                hits.append((match.start(), -len(match[0]), "context"))
        for phrase in phrases:
            for pos in _positions(query, phrase):
                if _negative(query, pos, phrase):
                    blocked[key] = "negated_or_read_only"
                    break
                is_name = phrase == short or phrase == name
                hits.append((pos, -len(phrase), "name" if is_name else "alias"))
        if hits and key not in blocked:
            evidence[key] = min(hits)
    return evidence, blocked, False
