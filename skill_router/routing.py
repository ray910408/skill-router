"""One local decision for zero, one or multiple skills. No skill code is executed."""

import re
from collections import defaultdict

from .classify import READ_ONLY, TOPICS, normalize
from .embeddings import semantic_search

# Intent cues work even for unclassified skills. User-defined aliases augment them.
CUES = {
    "qa": (
        "檢查網站",
        "測網站",
        "檢查網頁",
        "網站測試",
        "網站檢查",
        "網站走一遍",
        "test the site",
        "test the website",
        "check the website",
        "check the site",
        "browser test",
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
        "load testing",
        "stress test",
        "measure performance",
        "benchmarking",
        "response time",
    ),
    "code-review": (
        "審查程式碼",
        "程式碼檢查",
        "審查 pr",
        "看一下 pr",
        "review the code",
        "review the pr",
        "review this pr",
        "review this diff",
        "review the diff",
    ),
    "api-design": ("設計一個 api", "設計 rest", "design an api", "design a rest", "api 規格"),
    "diagnosing-bugs": ("偵錯", "排查", "找 bug", "找出根因", "debug", "diagnose", "troubleshoot"),
    "presentations": ("投影片", "簡報", "幻燈片", "ppt", "powerpoint", "slide deck"),
    "documents": ("文書檔", "word 檔", "word文件", "docx"),
    "imagegen": (
        "做一張圖",
        "生圖",
        "生成圖",
        "畫一張",
        "generate an image",
        "draw a",
        "illustration",
    ),
    "spreadsheets": ("試算表", "報表公式", "excel", "xlsx", "spreadsheet"),
}
CUES["qa"] += (
    "in a browser",
    "in the browser",
    "test checkout",
    "walk through the site",
    "瀏覽器測試",
)
CUES["api-design"] += (
    "openapi",
    "介面契約",
    "api 契約",
    "api contract",
    "api specification",
    "rest api",
)
CUES["diagnosing-bugs"] += ("stack trace", "根因", "錯誤原因", "追查", "當機原因")
for topic in TOPICS:
    head = topic.names[0]
    CUES[head] = (*CUES.get(head, ()), *topic.phrases)

_NEGATIVE = re.compile(
    r"(?:不用|不必|無需|不要|不需要|別|免了|取消|略過|跳過|不用再|不做|移除|不產生|不輸出|不做成|"
    r"\b(?:no|not|never|omit|skip|cancel|exclude|without|don't|do not)\b)"
)
_EXPLAIN = re.compile(
    r"(?:^|[,。])\s*(?:請|幫我|可以)?(?:解釋|說明.{0,12}(?:意思|是什麼)|什麼是|何謂|翻譯|"
    r"what (?:is|are|does)\b|explain\b|define\b|translate\b)|"
    r"是什麼意思|什麼叫|是什麼\??$|這個詞|不用執行|不使用技能|不要用技能|no skills?\b|do not run\b"
)
_READ_ONLY = (
    *READ_ONLY,
    "不修",
    "別改",
    "不要改",
    "只找",
    "只列",
    "唯讀",
    "read-only",
    "no fixes",
    "no changes",
    "do not change",
    "without changing",
    "without modifying",
)
_BOUNDARY = re.compile(
    r"[,，。；;\n、]|接著|然後|再來|最後|之後|接下來|\b(?:then|next|finally|and|but)\b"
)
_STOP = set(
    "the and for from this that with please can you use make into without when file just to how it our have show me test help need new".split()
)


def _position(query: str, key: str) -> int | None:
    if not key:
        return None
    left = r"(?<![a-z0-9_-])" if key[0].isascii() and key[0].isalnum() else ""
    right = r"(?![a-z0-9_-])" if key[-1].isascii() and key[-1].isalnum() else ""
    match = re.search(left + re.escape(key) + right, query)
    return match.start() if match else None


def _terms(value: str) -> set:
    return set(re.findall(r"[a-z][a-z0-9]{2,}", normalize(value))) - _STOP


def _negative(query: str, position: int, phrase: str) -> bool:
    prefix = _BOUNDARY.split(query[:position])[-1]
    suffix = _BOUNDARY.split(query[position + len(phrase) :])[0]
    return bool(
        _NEGATIVE.search(prefix[-28:])
        or re.match(r"\s*(?:先)?(?:不用|免了|取消|不必|就好不用做)", suffix)
    )


def signals(query: str, items: list[dict]) -> tuple[dict, set, bool]:
    """Map evidence to its task position. Restrictions apply before candidate ranking."""
    read_only = any(term in query for term in _READ_ONLY)
    repair = re.search(r"修好|修復|順便修|修正|修掉|\b(?:fix|repair|correct)\b", query)
    blocked = set()
    evidence = {}
    if _EXPLAIN.search(query):
        return {}, set(), True
    for item in items:
        short = normalize(item["name"]).split(":")[-1]
        if short == "qa" and read_only:
            blocked.add(item["id"])
            continue
        if short == "qa-only" and not read_only and repair:
            blocked.add(item["id"])
            continue
        phrases = {normalize(item["name"]), short, *CUES.get(short, ()), *item["aliases"]}
        if short == "qa-only":
            phrases.difference_update(READ_ONLY)
            if read_only:
                phrases.update(CUES["qa"])
                if "網站" in query:
                    phrases.add("網站")
        hits = []
        for phrase in phrases:
            pos = _position(query, phrase)
            if pos is None:
                continue
            if _negative(query, pos, phrase) or (short == "qa" and "excluding" in query[:pos]):
                blocked.add(item["id"])
                continue
            is_name = phrase == short or phrase == normalize(item["name"])
            hits.append((pos, -len(phrase), "name" if is_name else "alias"))
        if hits and item["id"] not in blocked:
            evidence[item["id"]] = min(hits)
    return evidence, blocked, False


def _version(group, agent, settings, quality, qterms):
    """Intent precedes preferences when unrelated skills happen to have the same name."""
    config = settings["values"]
    origin = settings["origins"]["strategy"]
    if pin := config["pin"]:
        return next((i for i in group if i["id"] == pin), None), "pin", settings["origins"]["pin"]
    if len(group) > 1:
        overlaps = [(i, len(qterms & _terms(i["description"]))) for i in group]
        best = max(n for _, n in overlaps)
        if best >= 2 and min(n for _, n in overlaps) == 0:
            group = [i for i, n in overlaps if n > 0]
    strategy = config["strategy"]
    order = config["order"]

    def native(i):
        return (
            not (i["native"] and i["agent"] == agent),
            not i["native"],
            not i["source"].endswith("-project"),
            i["source"],
            i["id"],
        )

    if strategy == "order":
        return (
            min(
                group,
                key=lambda i: (
                    order.index(i["source"]) if i["source"] in order else len(order),
                    native(i),
                ),
            ),
            "order",
            origin,
        )
    if strategy == "quality" and all(i["id"] in quality for i in group):
        return min(group, key=lambda i: (-quality[i["id"]], native(i))), "quality", origin
    return min(group, key=native), "native", origin


def _step(item, reason, strategy, origin):
    return {k: item[k] for k in ("id", "name", "source", "fingerprint")} | {
        "reason": reason,
        "strategy": strategy,
        "origin": origin,
    }


def local(query, items, config, overrides, lexical, quality, agent, cache, *, explicit=None):
    q = normalize(query)
    evidence, blocked, abstain = signals(q, items)
    excluded = []
    eligible = []
    for item in items:
        reasons = list(item["unavailable"])
        if item["id"] in blocked:
            reasons.append("negated_or_read_only")
        if reasons:
            excluded.append(
                {
                    "id": item["id"],
                    "source": item["source"],
                    "name": item["name"],
                    "reasons": reasons,
                }
            )
        else:
            eligible.append(item)
    result = {
        "steps": [],
        "excluded": excluded,
        "candidates": [],
        "_pool": [],
        "_uncertain": False,
        "abstained": abstain,
        "semantic": {"model": config["model"], "space": None, "cache_hits": 0, "fallback": None},
    }
    if explicit:
        item = next((i for i in eligible if i["id"] == explicit), None)
        if not item:
            raise ValueError("explicit skill unavailable, no replacement selected")
        result["steps"] = [_step(item, "explicit", "explicit", "request")]
        result["candidates"] = [explicit]
        return result
    if abstain:
        return result
    query_terms = _terms(q)
    groups = defaultdict(list)
    for item in eligible:
        groups[normalize(item["name"])].append(item)
    selected = []
    for group in groups.values():
        name = group[0]["name"]
        version, strategy, origin = _version(group, agent, overrides[name], quality, query_terms)
        if version is None:
            if any(i["id"] in evidence for i in group):
                raise ValueError("configured version unavailable, no replacement selected")
            continue
        selected.append((version, strategy, origin))
    if not selected:
        return result
    documents = {i["id"]: f"{i['name']} {i['description']}"[:4096] for i, _, _ in selected}
    vectors, status = semantic_search(query, documents, config, cache)
    result["semantic"] = status
    semantic = {key: (rank, score) for rank, (key, score) in enumerate(vectors)}
    lex_rank = {
        k: rank
        for rank, k in enumerate(
            sorted(
                (k for k in documents if k in lexical), key=lambda k: (-lexical[k], documents[k], k)
            )
        )
    }

    def score(key):
        # Reciprocal rank fusion without comparing raw BM25 and cosine scores.
        return (1 / (20 + lex_rank[key]) if key in lex_rank else 0) + (
            1 / (20 + semantic[key][0]) if key in semantic else 0
        )

    ranked = sorted(
        selected,
        key=lambda row: (
            row[0]["id"] not in evidence,
            -score(row[0]["id"]),
            row[0]["name"],
            row[0]["source"],
            row[0]["path"],
        ),
    )
    result["candidates"] = [
        i["id"]
        for i, _, _ in ranked
        if i["id"] in evidence or i["id"] in lex_rank or i["id"] in semantic
    ]
    # Keep one eligible version per name for Jev even when lexical recall is empty.
    # Do not persist the inventory in a resumable plan.
    result["_pool"] = [_step(i, "jev", strategy, origin) for i, strategy, origin in ranked]
    matches = []
    for item, strategy, origin in ranked:
        key = item["id"]
        if key in evidence:
            pos, neg_len, reason = evidence[key]
            matches.append((pos, neg_len, -score(key), item, strategy, origin, reason))
    # One winner per overlapping phrase. A multi-part query retains disjoint intents.
    end = -1
    for pos, neg_len, _, item, strategy, origin, reason in sorted(matches, key=lambda hit: hit[:3]):
        if pos < end:
            continue
        result["steps"].append(_step(item, reason, strategy, origin))
        end = pos - neg_len
    if not matches and not _NEGATIVE.search(q):
        # Avoid a forced nearest neighbour. Custom models require a configured threshold.
        threshold = config["thresholds"].get(
            config["model"], {"minilm": 0.55, "e5": 0.87}.get(config["model"])
        )
        for item, strategy, origin in ranked:
            key = item["id"]
            common = query_terms & _terms(item["description"])
            semantic_ok = (
                threshold is not None and key in semantic and semantic[key][1] >= threshold
            )
            lexical_ok = key in lex_rank and (len(common) >= 2 or lexical[key] >= 3 and len(q) >= 3)
            if lexical_ok or semantic_ok:
                result["steps"].append(
                    _step(item, "bm25" if lexical_ok else "semantic", strategy, origin)
                )
                break
    result["_uncertain"] = not matches or len(matches) > len(result["steps"])
    return result
