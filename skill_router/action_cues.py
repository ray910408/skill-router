"""Bilingual action and object pairs shared by skill descriptions and task routing."""

import re

# Bare nouns such as "word", "patch", "minutes" and "trace" have everyday
# meanings. Constrain the action, object and distance within each pattern.
CONTEXT = {
    "qa": re.compile(
        r"\b(?:verify|exercise|test|validate|check)\b[^.;]{0,65}\bbrowser\b[^.;]{0,30}"
        r"\b(?:navigation|journey|checkout|flow|controls?|forms?)\b|"
        r"\b(?:web app|website|checkout|user journeys?)\b[^.;]{0,58}\b(?:in|using) (?:a |the )?(?:real )?browser\b|"
        r"瀏覽器(?:端)?(?:功能|流程|互動)?(?:驗收|實測|驗證)"
    ),
    "frontend-design": re.compile(
        r"\b(?:responsive|adaptive|mobile[- ]first)\b[^.;]{0,20}\b(?:web[- ]?page|website|web) layout\b|"
        r"(?:網頁|網站|首頁)[^。;]{0,30}(?:版面|排版|視覺設計|響應式設計)"
    ),
    "remotion": re.compile(
        r"\b(?:edit|cut|trim|splice)\b[^.;]{0,24}\b(?:clips|footage|video)\b|"
        r"(?:錄影|影片|短片|影像素材)[^,。;]{0,18}(?:剪輯|剪成|裁剪|拼接|剪接)"
    ),
    "plan": re.compile(
        r"(?:安排|規劃|擬定|分解)[^,。;]{0,22}(?:分階段實作|實作步驟|里程碑|專案時程)|"
        r"\b(?:plan|outline|schedule)\b[^.;]{0,24}\b(?:implementation phases|project milestones)\b"
    ),
    "documents": re.compile(
        r"(?<![a-z])word\s*(?:範本|範例|模板|報告|公文|文件|格式|合約|表單|文稿|檔案?|申請書|"
        r"[\u3400-\u9fff]{0,8}手冊|(?:forms?|reports?|handbooks?|templates?|contracts?|guides?|files?)\b)|"
        r"(?:可編輯|可修改)(?:的)?\s*word(?![a-z])|\beditable word (?:document|handoff|memo|draft|copy)\b|"
        r"\bword[- ](?:style|format)\b[^,.]{0,32}\b(?:letter|memo|document|proposal|draft)\b"
    ),
    "presentations": re.compile(
        r"\b(?:speaker|presenter)\s+notes\b|\b(?:\d+|[a-z]+)[ -]slide (?:deck|briefing|talk)\b"
    ),
    "code-review": re.compile(
        r"\b(?:review|inspect|examine|look over|look through|check)\b[^,.;!?]{0,48}"
        r"(?:\b(?:pr|pull request|merge request|diff|patch)\b|\.(?:patch|diff)\b)|"
        r"(?:審|檢查|檢視|看一下|看看)(?:閱|查)?(?:這|那)?一?(?:個|份|次|支)?\s*"
        r"(?:pr(?![a-z])|變更集|合併請求|[^,。.;]{0,64}\.(?:patch|diff)(?![a-z]))"
    ),
    "diagnosing-bugs": re.compile(
        r"\b(?:trace|isolate|investigate|reproduce|debug)\b[^.]{0,85}"
        r"\b(?:logs?|crash|fail(?:ed|ure)?|bugs?|exceptions?|cause)\b|"
        r"\b(?:cause|failure|bug)\b[^.]{0,45}\b(?:trace|logs?|reproduction)\b|"
        r"(?:錯誤|異常|失敗|崩潰|當機|故障).{0,24}(?:原因|重現|追蹤)|"
        r"(?:堆疊|錯誤日誌|錯誤紀錄|\.log\b|\.trace\b)[^。;]{0,32}(?:比對|定位|追蹤|追查|找出)"
    ),
    "unit-tests": re.compile(
        r"\b(?:write|add|create|extend|generate|cover)\b[^,.]{0,45}\b(?:pytest|jest|unittest|junit)\b|"
        r"\bisolated (?:regression )?tests?\b|(?:寫|補|增加).{0,12}(?:pytest|jest|junit)\b|"
        r"(?:函式|方法|類別|獨立執行|隔離的)[^,。;]{0,24}回歸測試|"
        r"測試框架[^,。;]{0,40}(?:獨立|隔離|互不相依)[^,。;]{0,8}(?:測試|案例)"
    ),
    "api-design": re.compile(
        r"(?:http|rest|api)\s*(?:介面|接口|契約|規格|規範|設計)|"
        r"\b(?:http|rest|api) (?:contract|interface|specification|schema)s?\b|"
        r"\b(?:design|specify|define|draft)\b[^.]{0,48}\b(?:endpoints?|apis?|request schema|rest resources)\b|"
        r"(?:設計|定義|擬定)\s*(?:webhook|rest|http|graphql)?\s*api(?![a-z])"
    ),
    "database-migrations": re.compile(
        r"\b(?:reversible|forward|rollback|database|schema|sql)\s+migrations?\b|"
        r"\b(?:reversible|rollback|forward and rollback|up and down)\s+"
        r"(?:sql|postgresql|mysql|sqlite)\b|"
        r"\b(?:postgresql|mysql|sqlite|sql)\b[^.,;。]{0,24}"
        r"(?:\b(?:up and down|forward and rollback|backfill)\b|正向.{0,8}(?:回滾|還原|復原)|forward.{0,8}rollback)|"
        r"(?:資料表|資料庫).{0,32}(?:新增|加上|刪除|更改|變更).{0,20}(?:欄位|索引|約束)|"
        r"(?:升級|回復|回滾|還原).{0,20}sql\s*腳本"
    ),
    "imagegen": re.compile(
        r"\b(?:draw|paint|illustrate) (?:an?|the|my|our)\b(?![^.;]{0,60}\b(?:diagram|flowchart|mermaid)\b)|"
        r"畫一張(?![^,。;]{0,30}(?:流程圖|循序圖|關聯圖|mermaid))|"
        r"(?:做一張|繪製|原創|畫出|製作|設計)[^,。;]{0,32}(?:橫幅|示意圖|插圖|海報)|"
        r"(?:相片|照片|商品照|圖片|人像).{0,40}(?:去除|修掉|移除|修圖|調色|裁切|換背景)|"
        r"(?:修復|修整|修飾|調整)[^,。;]{0,12}(?:照片|插圖|圖像|相片)|"
        r"\b(?:photo|image|picture)\b[^.;]{0,50}\bremov(?:e|ing) (?:the |its )?background\b"
    ),
    "meeting-minutes": re.compile(
        r"\b(?:draft|prepare|write|summarize)\s+(?:the |formal |meeting )?minutes\b|"
        r"(?<!hours )(?<!seconds )\b(?:into|as) (?:formal )?minutes\b(?= (?:with|that|and|for))|"
        r"(?:整理|列出|列明|摘要|摘出|會中|歸納|記下|寫下)[^,。;]{0,24}(?:定案|定下來|決議|決策|確定的事項)"
        r"[^。;]{0,40}(?:待辦|負責人|期限|接手|追蹤)"
    ),
    "benchmark": re.compile(
        r"(?:測量|比較|對比|量測|統計|實測|測試)[^。;]{0,38}(?:請求延遲|延遲分布|延遲和|吞吐量|每秒能處理)|"
        r"(?:延遲|處理量)[^。;]{0,12}(?:百分位|處理量|失敗率|p95|p99)"
    ),
    "audio-transcription": re.compile(
        r"逐字(?:打出|記下|聽寫)|打逐字稿|(?:打出|製作|產生|輸出|轉成|轉為)[^,。;]{0,15}逐字稿|"
        r"\b(?:prepare|create|produce|make|write)\b[^,.;]{0,32}\bverbatim transcript\b|"
        r"\.(?:m4a|wav|mp3|flac|ogg)\b[^.;。]{0,42}\b(?:verbatim|transcript|speaker labels)\b"
    ),
    "release-notes": re.compile(
        r"版本公告|(?:撰寫|寫給|整理成|已合併|發行|發布|軟體|版本)[^,。;]{0,32}更新紀錄|"
        r"\b(?:release|version) announcements?\b"
    ),
}
