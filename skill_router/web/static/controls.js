import { $, api, button, el, empty, fields, info, label, optionLabel, preview, rev, run, selectOptions } from "./ui.js";

const choices = {
  mode: ["local", "hybrid", "jev"], privacy: ["redacted", "full"],
  model: ["minilm", "e5", "onnx", "ollama", "off"], strategy: ["native", "quality", "order"],
  classification: ["semantic", "manual"],
};

const EFFECTS = { "read-only": "唯讀", modifying: "會修改" };

function percent(value) {
  return typeof value === "number" ? Math.round(value * 100) + "%" : "—";
}

function recallList(items, detail) {
  const list = el("ol", "steps");
  for (const item of items) {
    const effect = item.effect ? EFFECTS[item.effect] || item.effect : "未分類";
    const parts = detail
      ? ["信心 " + percent(item.confidence), "關鍵字名次 " + (item.lexical ?? "—"),
        "語意分數 " + (typeof item.semantic === "number" ? item.semantic.toFixed(3) : "—")]
      : ["信心 " + percent(item.confidence)];
    list.append(el("li", null, el("strong", null, item.name || item.id), el("span", "pill", item.source || ""),
      el("span", item.effect === "modifying" ? "badge pending" : "badge", effect),
      el("p", "description", parts.join(" · "))));
  }
  return list;
}

export function simulate() {
  for (const button of document.querySelectorAll("[data-sample]")) {
    button.onclick = () => { $("task").value = button.dataset.sample; $("task").focus(); };
  }
  const target = $("simulation");
  $("simulator").onsubmit = event => {
    event.preventDefault();
    run(async () => {
      target.replaceChildren(empty("正在比對技能", "正在檢查本機索引與版本限制。"));
      const options = { mode: $("mode").value, model: $("model").value, privacy: $("privacy").value, role: $("role").value };
      let data;
      try {
        data = await api("route", { query: $("task").value, ...options });
      } catch (error) {
        target.replaceChildren(empty("尚未取得結果", "請確認本機服務是否就緒後再試。"));
        throw error;
      }
      rev(data.revision);
      const result = el("section", "panel padded stack",
        el("div", "section-title", el("h2", null, "召回結果 · " + (data.role === "replace" ? "取代" : "輔助")),
          el("span", data.requests > 0 ? "badge blocked" : "badge", "外部請求 " + data.requests)),
        el("p", "hint", "路由器只召回並排序候選技能，不會替你選擇或安排順序；是否使用、用哪個、何種順序由主機模型決定。"),
        info([["路由模式", label(data.mode) + " → " + label(data.actual_mode)],
          ["隱私模式", label(data.privacy)], ["指定模型", label(data.model)],
          ["語意搜尋", data.semantic?.space ? "已使用" : data.semantic?.fallback ? "已退回關鍵字" : "未使用"]]));
      const fallbacks = [...new Set([data.fallback, data.semantic?.fallback].filter(Boolean))];
      if (fallbacks.length) result.append(el("p", "notice warn", "替代處理 · " + fallbacks.map(label).join("、")));
      const ranked = data.items || [];
      const shortlist = data.shortlist || [];
      const shown = shortlist.map(id => ranked.find(item => item.id === id)).filter(Boolean);
      result.append(el("h3", null, "短名單（主機模型會看到）"));
      if (shown.length) {
        result.append(recallList(shown, false));
      } else {
        result.append(el("p", "hint", "本次沒有召回任何技能。"));
      }
      if (ranked.length) {
        result.append(el("details", null, el("summary", null, "完整排名 · " + ranked.length + " 筆"),
          recallList(ranked, true)));
      }
      if (data.excluded?.length) {
        const excluded = el("details", null, el("summary", null, "排除原因 · " + data.excluded.length));
        for (const item of data.excluded) {
          excluded.append(el("div", "excluded", el("strong", null, item.name), el("span", "muted", item.source),
            el("p", null, item.reasons.map(label).join("、"))));
        }
        result.append(excluded);
      }
      target.replaceChildren(result);
    });
  };
  return async () => {
    const data = await api("config");
    rev(data.revision);
    for (const key of ["mode", "privacy", "model"]) {
      selectOptions($(key), choices[key], data.values[key], label);
    }
    target.replaceChildren(el("section", "panel", empty("等待模擬", "輸入任務後，這裡會顯示召回的短名單、完整排名與排除原因。")));
  };
}

function configControl(data, key, scope) {
  const current = data.values[key];
  const origin = data.origins[key];
  const target = scope + ($("skill-name").value.trim() ? ":skill" : "");
  const precedence = ["default", "global", "global:skill", "project", "project:skill"];
  const masked = precedence.indexOf(target) < precedence.indexOf(origin);
  const input = el(choices[key] ? "select" : "input");
  input.id = "option-" + key;
  const show = Array.isArray(current) ? current.join(", ") : optionLabel(key, current);
  if (choices[key]) {
    selectOptions(input, choices[key], current, v => optionLabel(key, v));
  } else {
    input.value = Array.isArray(current) ? current.join(", ") : current;
    input.placeholder = key === "order" ? "依序輸入來源，以逗號分隔" : "輸入技能識別碼";
  }
  const title = el("label", null, fields[key]);
  title.htmlFor = input.id;
  const reset = el("input");
  reset.type = "checkbox";
  const hint = el("div", "stack compact", title,
    el("span", "hint", "生效於" + label(origin) + " · " + (show || "未設定")));
  if (masked) hint.append(el("span", "hint warn-text", "此層級會被較高優先序覆寫"));
  const inherit = el("label", "check", reset, "移除此層設定");
  inherit.hidden = target !== origin;
  let changed = false;
  reset.onchange = () => { input.disabled = reset.checked; };
  input.addEventListener("input", () => { changed = true; });
  $("config-rows").append(el("div", "setting", hint, el("div", "stack compact", input, inherit)));
  return () => {
    if (reset.checked) return null;
    if (!changed) return undefined;
    const raw = input.value.trim();
    if (key === "order") return raw.split(/[,、，]/).map(v => v.trim()).filter(Boolean);
    return raw || null;
  };
}

function sourceControls(data, sources) {
  const target = $("source-rows");
  target.replaceChildren();
  const custom = data.values.sources;
  const policies = data.values.policies;
  const keys = [...new Set([...sources, ...custom.map(s => s.key), ...Object.keys(policies)])];
  if (!keys.length) {
    target.append(empty("尚未掃描來源", "請使用 CLI 掃描專案後，重新整理此頁。", "folder"));
    return;
  }
  for (const key of keys) {
    const item = custom.find(s => s.key === key);
    const select = el("select");
    select.setAttribute("aria-label", key + " 分類策略");
    selectOptions(select, ["smart", "auto", "manual"], policies[key] || "smart", label);
    const title = el("div", "stack compact", el("strong", null, key),
      el("span", "hint", item ? item.root : "原生來源"));
    const actions = el("div", "actions", select, button("預覽策略", "secondary", () =>
      preview([{ action: "config", scope: "project", values: { policies: { ...policies, [key]: select.value } } }])));
    if (item && item.enabled !== false) {
      actions.append(button("停用", "ghost", () => preview([{ action: "disable_source", key }])));
    } else if (item) {
      title.append(el("span", "badge blocked", "已停用"));
    }
    target.append(el("div", "setting", title, actions));
  }
}

const modelFailures = {
  cache_error: "無法使用暫存空間",
  dependency_missing: "缺少推論相依套件",
  inference_error: "本機推論失敗",
  invalid_input: "測試輸入無效",
  invalid_output: "模型輸出無效",
  io_error: "無法讀取本機模型",
  ollama_error: "本機 Ollama 推論失敗",
  ollama_model_changed: "檢查期間 Ollama 模型已變更",
  ollama_model_missing: "Ollama 缺少指定的本機模型",
};

function modelReadiness(revision) {
  const status = el("p", "hint", "尚未檢查");
  status.setAttribute("role", "status");
  const hint = el("p", "hint", "檢查目前專案已套用的模型設定。請先套用想檢查的變更。");
  hint.id = "model-check-hint";
  const check = el("button", "secondary", "檢查本機模型");
  check.type = "button";
  check.setAttribute("aria-describedby", hint.id);
  const panel = el("div", "setting", el("div", "stack compact", hint, status),
    el("div", "actions", check));
  const stale = "設定已變更，請重新整理設定後再檢查。";
  check.onclick = async () => {
    if (check.getAttribute("aria-disabled") === "true") return;
    check.setAttribute("aria-disabled", "true");
    status.textContent = "正在檢查本機模型…";
    try {
      const data = await api("model-check");
      if (!panel.isConnected) return;
      if (data.revision.settings !== revision.settings) {
        status.textContent = stale;
      } else if (data.status === "ready") {
        const backend = data.backend === "ollama-local" ? "本機 Ollama" : "ONNX Runtime CPU";
        status.textContent = `可用 · ${label(data.model)} · ${backend} · ${data.dimension} 維`;
      } else if (data.status === "disabled") {
        status.textContent = "已關閉語意搜尋";
      } else {
        const reason = modelFailures[data.fallback] || label(data.fallback);
        status.textContent = `無法使用 · ${label(data.model)} · ${reason}`;
      }
    } catch (error) {
      if (panel.isConnected) {
        status.textContent = error.status === 409 ? stale : "無法完成檢查。請確認 Dashboard 的連線狀態。";
      }
    } finally {
      check.removeAttribute("aria-disabled");
    }
  };
  return panel;
}

export function settings() {
  let modelPanel;
  const reload = async () => {
    const name = $("skill-name").value.trim();
    const scope = $("scope").value;
    modelPanel?.remove();
    const [data, catalog] = await Promise.all([api("config", { name }), api("search")]);
    if (name !== $("skill-name").value.trim() || scope !== $("scope").value) return;
    rev(data.revision);
    const keys = name ? ["strategy", "order", "pin"] : ["strategy", "order", "mode", "privacy", "model", "classification"];
    $("config-title").textContent = label(scope) + "設定" + (name ? " · " + name : "");
    $("config-rows").replaceChildren();
    const controls = keys.map(key => [key, configControl(data, key, scope)]);
    if (!name) {
      modelPanel = modelReadiness(data.revision);
      $("config-rows").append(modelPanel);
      $("config-rows").append(el("p", "hint", "語意分類支援 MiniLM 和 E5。請在套用後執行 skill-router scan，完全自動的來源會直接採用建議。"));
    }
    $("config-form").hidden = false;
    $("config-form").onsubmit = e => {
      e.preventDefault();
      run(async () => {
        const values = {};
        for (const [key, read] of controls) {
          const next = read();
          if (next !== undefined) values[key] = next;
        }
        if (!Object.keys(values).length) throw new Error("請先選擇要變更的設定。");
        await preview([{ action: "config", scope, name, values }]);
      });
    };
    $("source-section").hidden = Boolean(name) || scope === "global";
    sourceControls(data, catalog.sources);
  };
  $("config-scope").onsubmit = e => { e.preventDefault(); run(reload); };
  $("config-scope").oninput = () => {
    modelPanel?.remove();
    $("config-form").hidden = $("source-section").hidden = true;
  };
  return reload;
}

function number(value, suffix = "", factor = 1) {
  return Number.isFinite(value) ? (value * factor).toLocaleString("zh-Hant", { maximumFractionDigits: 2 }) + suffix : "未驗證";
}

export function benchmark() {
  return async () => {
    const data = await api("benchmark");
    const target = $("benchmark");
    if (!data.runs?.length) {
      target.replaceChildren(el("div", "panel",
        empty("尚無比較結果", "在終端機執行 skill-router benchmark，完成後重新整理。")));
      return;
    }
    const table = el("table", "metrics");
    const head = ["模型與路由", "樣本", "選用吻合", "前 3 召回", "Context", "p50", "p95", "費用"];
    const header = el("tr", null, ...head.map(k => el("th", null, k)));
    table.append(el("caption", "sr-only", "最近一次基準比較"), el("thead", null, header));
    const body = el("tbody");
    const more = [];
    for (const run of data.runs) {
      const name = label(run.model) + " · " + label(run.actual_mode);
      const title = el("th", null, name);
      title.scope = "row";
      if (run.fallback) title.append(el("p", "hint warn-text", label(run.mode) + " → " + run.fallback));
      const columns = [number(run.cases), number(run.exact, "%", 100), number(run.recall_at_3, "%", 100),
        number(run.context_tokens, " tokens"), number(run.p50_ms, " ms"), number(run.p95_ms, " ms"),
        run.cost == null ? "未驗證" : String(run.cost)];
      body.append(el("tr", null, title, ...columns.map(v => el("td", null, v))));
      if (run.failures?.length) {
        const failures = el("details", "panel padded", el("summary", null, name + " · " + run.failures.length + " 筆未吻合"));
        for (const item of run.failures) {
          const details = Object.entries(item).map(([key, value]) => [fields[key] || key,
            Array.isArray(value) ? value.join("、") : String(value)]);
          failures.append(info(details));
        }
        more.push(failures);
      }
    }
    table.append(body);
    const scroll = el("div", "table-scroll", table);
    scroll.tabIndex = 0;
    target.replaceChildren(el("div", "panel", el("div", "panel-head", el("h2", null, "模型與路由比較"),
      el("span", "muted", data.runs.length + " 組結果")), scroll),
      el("p", "hint", data.note || "缺少實測的指標標為未驗證。"), ...more);
  };
}
