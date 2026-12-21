// Supply skill text as text nodes only. Never interpret HTML or Markdown from a catalog.
export const $ = id => document.getElementById(id);
export const page = document.body.dataset.page;
export const current = { project: "", agent: "", revision: null };
export const agents = { codex: "Codex", claude: "Claude Code", cursor: "Cursor" };
export const fields = {
  mode: "路由模式", privacy: "隱私模式", model: "語意模型", strategy: "同名選版",
  order: "來源順序", pin: "固定技能代號", policies: "分類策略", sources: "自訂來源",
  category: "主分類", tags: "標籤", pending: "待確認", effect: "影響",
  classification: "分類方式",
};
export const labels = {
  local: "本機", hybrid: "混合", jev: "Jev 主導",
  redacted: "脫敏", full: "完整語意", minilm: "Multilingual MiniLM", e5: "Multilingual E5",
  onnx: "自訂 ONNX", ollama: "本機 Ollama", off: "關閉語意搜尋", native: "原生優先",
  quality: "依品質", order: "自訂來源順序", smart: "依信心分流", auto: "完全自動",
  manual: "人工審核", disabled: "已停用", incompatible: "不相容", not_manual: "限模型呼叫",
  not_automatic: "不可自動呼叫", missing_tools: "缺少工具", name: "名稱符合",
  description: "描述符合", conflict: "多個分類符合", no_rule: "尚無符合的分類",
  excluded: "描述中的分類已排除",
  none: "不使用技能", direct: "直接使用", staged: "分階段載入", global: "全域",
  project: "專案", "global:skill": "全域個別技能", "project:skill": "專案個別技能",
  default: "內建預設", lexical: "關鍵字搜尋", alias: "別名符合", exact: "精確符合",
  simulation: "模擬僅使用本機路由", model_missing: "缺少本機模型", timeout: "推論逾時",
  worker_error: "模型程序失敗", ollama_unavailable: "無法連線至本機 Ollama",
  ollama_unverified: "無法確認為本機推論", invalid_config: "模型設定無效",
  invalid_model_spec: "模型規格不符", model_mismatch: "模型不符", negated_or_read_only: "不符合任務限制",
  bm25: "BM25 關鍵字命中", semantic: "語意相符", explicit: "明確指定",
  repair_not_requested: "未要求修復網站",
  context: "動作與對象相符",
  cancelled: "已取消任務",
  "read-only": "唯讀", modifying: "會修改", declared: "作者宣告", tools: "依允許工具判斷",
  uncertain: "語意信心不足", no_model: "未產生建議（模型關閉或無法使用）",
};
export const label = v => Object.hasOwn(labels, v) ? labels[v] : String(v ?? "—");
export const optionLabel = (key, value) => key !== "classification" ? label(value)
  : value === "semantic" ? "本機語意建議，依分類策略套用" : value === "manual" ? "不產生建議，全部人工分類"
  : label(value);
export const effect = value => value ? label(value) : "未知";
export const category = s => s ? s.split("/").join(" › ") : "未分類";
export function el(tag, cls, ...children) {
  const x = document.createElement(tag);
  if (cls) x.className = cls;
  x.append(...children.filter(child => child != null));
  return x;
}
export function icon(name) {
  const create = key => document.createElementNS("http://www.w3.org/2000/svg", key);
  const svg = create("svg"), use = create("use");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}
export function button(title, cls, action) {
  const control = el("button", cls, title);
  control.type = "button";
  control.addEventListener("click", () => run(action));
  return control;
}
export function selectOptions(input, values, selected, show = v => v) {
  input.replaceChildren(...values.map(v => new Option(show(v), v, false, v === selected)));
}
export function info(entries) {
  const list = el("dl", "pairs");
  for (const [key, value] of entries) {
    list.append(el("dt", null, key), el("dd", null, value === "" || value == null ? "—" : value));
  }
  return list;
}
export function empty(title, msg, symbol = page) {
  return el("div", "empty", icon(symbol), el("h3", null, title), el("p", null, msg));
}
export function rev(r) {
  current.revision = r;
  $("revision").textContent = r ?
    "修訂版本　目錄 " + r.catalog + "　審核 " + r.review + "　設定 " + r.settings : "";
}
const messages = {
  400: "無法處理這項操作。請核對輸入值、批次代號及變更內容。",
  401: "此分頁未授權或已過期。請重新啟動 skill-router dashboard，使用新的終端機連結。",
  403: "這項操作未獲授權。請從這個分頁重新預覽。",
  409: "資料已有變更或該版本無法使用。請關閉此視窗、重新整理後再預覽。",
  413: "內容過長，請減少單次變更項目。",
  500: "本機服務發生錯誤，請確認資料庫狀態。",
};
export async function api(endpoint, params = {}) {
  const response = await fetch("/api/" + endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": sessionStorage.getItem("sr.csrf") || "" },
    body: JSON.stringify({ project: current.project, agent: current.agent, ...params }),
    signal: AbortSignal.timeout(90000),
  });
  if (!response.ok) {
    const error = new Error(messages[response.status] || "連線失敗。");
    error.status = response.status;
    throw error;
  }
  return response.json();
}
let busy = false, toastTimer;
export async function run(action) {
  if (busy) return;
  busy = true;
  $("alert").hidden = $("dialog-error").hidden = true;
  document.body.setAttribute("aria-busy", "true");
  try {
    await action();
  } catch (error) {
    const notice = $($("dialog").open ? "dialog-error" : "alert");
    notice.hidden = false;
    notice.textContent = error instanceof TypeError || error instanceof DOMException ?
      "無法連線至本機服務。請檢查終端機中的 Dashboard 狀態。" : error.message;
    notice.scrollIntoView({ block: "nearest" });
  } finally {
    document.body.removeAttribute("aria-busy");
    busy = false;
  }
}
export function notify(text) {
  clearTimeout(toastTimer);
  $("status").textContent = text;
  toastTimer = setTimeout(() => { $("status").textContent = ""; }, 5500);
}
export function dialog(title, content, ...actions) {
  $("dialog-title").textContent = title;
  $("dialog-error").hidden = true;
  $("dialog-main").replaceChildren(content);
  $("dialog-actions").replaceChildren(...actions);
  $("dialog-actions").hidden = !actions.length;
  if (!$("dialog").open) $("dialog").showModal();
  $("dialog-main").parentElement.scrollTop = 0;
  $("close").focus();
}
const historyKey = () => "sr.history." + current.project;
const recent = () => JSON.parse(sessionStorage.getItem(historyKey()) || "[]");

function summary(value) {
  if (value == null) return "沿用其他層級";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (Array.isArray(value)) return value.map(item =>
    item?.key ? item.key + (item.enabled === false ? "（停用）" : "（啟用）") : item
  ).join("、") || "無";
  if (typeof value === "object") return Object.entries(value)
    .map(([k, v]) => k + " → " + summary(v)).join("、") || "無";
  return label(value) || "未設定";
}

function renderDiff(batch) {
  const content = el("div", "stack", el("p", "hint", "批次代號 ", el("code", null, batch.operation)));
  for (const change of batch.changes) {
    const title = change.scope ? label(change.scope) + "設定" : change.source;
    const node = el("div", "panel diff", el("h3", null, change.name || title),
      change.name ? el("small", "muted", title) : null);
    for (const key of Object.keys(change.after)) {
      const field = fields[key] || key;
      const format = key === "category" ? category : key === "effect" ? effect : value =>
        key === "classification" && value != null ? optionLabel(key, value) : summary(value);
      const oldValue = format(change.before[key]), newValue = format(change.after[key]);
      node.append(el("div", "comparison", el("strong", null, field),
        el("div", "prior", oldValue), icon("forward"), el("div", "next", newValue)));
    }
    content.append(node);
  }
  return content;
}

export async function preview(changes, undo = null) {
  const revision = current.revision || (await api("config")).revision;
  const batch = await api("preview", { changes, undo, revision });
  const apply = button(undo ? "確認回復" : "確認套用", "primary", async () => {
    apply.disabled = true;
    const operation = batch.operation;
    sessionStorage.setItem(historyKey(), JSON.stringify([operation, ...recent()].slice(0, 15)));
    let result;
    try {
      result = await api("apply", { operation });
    } catch (error) {
      if (error.status && error.status < 500) throw error;
      // Query the operation once. Never replay a write automatically.
      try { result = await api("inspect", { operation }); } catch { /* report unknown below */ }
      if (!result?.applied) throw new Error("尚未確認是否套用，請至異動紀錄查詢這個批次。");
    }
    $("dialog").close();
    notify("已" + (undo ? "回復" : "套用") + " " + result.changes.length + " 項變更，可至異動紀錄查看。");
    await current.reload();
  });
  dialog((undo ? "預覽回復" : "預覽變更") + " · " + batch.changes.length + " 項",
    renderDiff(batch), button("取消", "secondary", () => $("dialog").close()), apply);
}

export function historyDialog() {
  const inspect = async operation => {
    const batch = await api("inspect", { operation });
    const actions = [button("返回", "secondary", historyDialog)];
    if (batch.applied) actions.push(button("預覽回復", "primary", () => preview([], operation)));
    dialog(batch.applied ? "已套用的批次" : "尚未套用", renderDiff(batch), ...actions);
  };
  const input = el("input");
  input.placeholder = "輸入 CLI、MCP 或本頁的批次代號";
  input.maxLength = 256;
  const box = el("div", "stack", el("label", null, "查詢目前專案的異動", input),
    button("查詢批次", "primary", () => inspect(input.value.trim())));
  if (recent().length) {
    box.append(el("h3", null, "此分頁最近送出的批次"));
    for (const id of recent()) box.append(button(id, "secondary mono", () => inspect(id)));
  }
  dialog("異動紀錄", box);
}
