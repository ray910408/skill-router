import { $, api, button, category, dialog, effect, el, empty, icon, info, label, page, preview, rev, run, selectOptions } from "./ui.js";

const status = item => item.unavailable.length ?
  el("span", "badge blocked", label(item.unavailable[0])) : el("span", "badge", "可用");
const pills = values => el("div", "pills", ...values.map(value => el("span", "pill", value)));
const fingerprint = item => item.fingerprint.slice(0, 12);
const tags = value => [...new Set(value.split(/[,，、]/).map(s => s.trim()).filter(Boolean))];

function classification(item, proposal = false) {
  const value = proposal ? item.proposal : item;
  const score = proposal && value.reason === "semantic"
    ? el("span", "hint", label(value.model) + " · 相似度 " + value.similarity.toFixed(3) +
      " · 領先次名 " + value.margin.toFixed(3))
    : null;
  const basis = proposal && value.effect_reason ? " · " + label(value.effect_reason) +
    (value.effect_reason === "semantic" ? " " + value.effect_margin.toFixed(3) : "") : "";
  return el("div", "stack compact", el("span", "muted", proposal ?
    "建議 · " + label(value.reason) : "目前"), category(value.category), pills(value.tags), score,
    el("span", "hint", "影響 · " + effect(value.effect) + basis));
}

function editor(item, initial) {
  const field = el("input");
  field.maxLength = 256;
  field.value = initial.category || item.category;
  field.placeholder = "例如 Documents/PDF";
  const clear = el("input");
  clear.type = "checkbox";
  clear.addEventListener("change", () => { field.disabled = clear.checked; });
  const tagInput = el("input");
  tagInput.value = initial.tags.join(", ");
  tagInput.placeholder = "使用逗號分隔多個標籤";
  let tagsEdited = false;
  tagInput.addEventListener("input", () => { tagsEdited = true; });
  clear.addEventListener("change", () => {
    if (!tagsEdited) tagInput.value = (clear.checked ? item.tags : initial.tags).join(", ");
  });
  const impact = el("select");
  selectOptions(impact, ["", "read-only", "modifying"], initial.effect || "", effect);
  // An author's declaration is final and cannot be reviewed.
  impact.disabled = item.declared_effect != null;
  if (impact.disabled) impact.title = "技能作者已宣告影響";
  const form = el("div", "edit-fields",
    el("div", "stack compact", el("label", null, "主分類", field),
      el("label", "check", clear, "設為未分類")), el("label", null, "標籤", tagInput),
    el("label", null, "影響", impact));
  function change() {
    const next = tags(tagInput.value);
    const add = next.filter(tag => !item.tags.includes(tag));
    const remove = item.tags.filter(tag => !next.includes(tag));
    const value = field.value.trim();
    const chosen = impact.value;
    const effects = impact.disabled || chosen === (item.effect || "") ? {} :
      chosen ? { effect: chosen } : { clear_effect: true };
    if (clear.checked) return { id: item.id, action: "edit", clear_category: true, ...effects, add, remove };
    if (!value && !add.length && !remove.length && !Object.keys(effects).length) {
      field.focus();
      throw new Error("請填寫主分類、修改標籤或影響。");
    }
    return { id: item.id, action: "edit", ...(value ? { category: value } : {}), ...effects, add, remove };
  }
  return { form, change };
}

function reviewRow(item, sync) {
  const box = el("input");
  box.type = "checkbox";
  box.addEventListener("change", sync);
  const { form, change } = editor(item, item.proposal);
  const edit = el("details", "edit", el("summary", null, "調整建議"), form);
  let modified = false;
  form.addEventListener("input", () => { modified = true; box.checked = true; sync(); });
  const row = el("article", "review-row",
    el("div", "review-head", el("label", "check", box, item.name),
      el("span", "muted", item.source + " · " + (item.version || fingerprint(item)))),
    el("div", "compare", classification(item), icon("forward"), classification(item, true)), edit);
  return {
    box, row,
    change: action => (action === "accept" && modified) ? change() : { id: item.id, action },
  };
}

async function showVersions(item) {
  const box = el("div", "stack");
  let offset = 0, more;
  do {
    const data = await api("search", { query: item.name, offset });
    const exact = data.items.filter(other => other.name === item.name);
    for (const other of exact) {
      box.append(el("section", "panel padded stack compact", el("h3", null, other.source),
        info([["版本", other.version], ["識別碼", other.id], ["指紋", fingerprint(other)],
          ["使用狀態", other.unavailable.map(label).join("、") || "可用"],
          ["主分類", category(other.category)], ["用途", other.description]])));
    }
    offset += data.items.length;
    more = data.items.length > 0 && offset < data.total && exact.length === data.items.length;
  } while (more && offset < 500);
  if (!box.childElementCount) box.append("版本清單已變動，請重新整理。");
  dialog(item.name + " · 同名版本", box);
}

function showDetail(item, focus = false) {
  const panel = $("detail");
  for (const row of $("results").children) {
    row.setAttribute("aria-pressed", String(row.dataset.id === item.id));
  }
  const read = button("預覽正文", "secondary", async () => {
    const result = await api("read", { id: item.id, fingerprint: item.fingerprint });
    dialog(item.name + " · 純文字", el("pre", "content", result.content));
  });
  read.disabled = !item.manual || item.unavailable.some(reason => reason !== "not_automatic");
  if (read.disabled) read.title = "此技能不允許目前 Agent 手動開啟";
  const change = button("修改分類", "secondary", () => {
    const { form, change } = editor(item, item);
    dialog(item.name + " · 修改分類與影響", form, button("預覽變更", "primary", () => preview([change()])));
  });
  panel.replaceChildren(
    el("div", "panel-head", el("h2", null, "技能詳情"), status(item)),
    el("div", "padded stack",
      el("div", "stack compact", el("h3", "skill-title", item.name), el("p", "description", item.description)),
      info([["版本來源", item.source], ["版本", item.version || "未標示"], ["識別碼", el("code", null, item.id)],
        ["主分類", category(item.category)], ["標籤", item.tags.length ? pills(item.tags) : "—"],
        ["影響", effect(item.effect) + (item.declared_effect ? "（作者宣告）" : "")],
        ["判斷依據", item.unavailable.map(label).join("、") || "符合目前 Agent 條件"],
        ["必要工具", item.requires.join("、") || "未指定"], ["手動點名", item.manual ? "允許" : "不允許"]]),
      item.proposal.reason === "semantic" ? classification(item, true) : null,
      el("div", "actions", button("比較同名版本", "secondary", () => showVersions(item)), read, change),
      el("details", null, el("summary", null, "位置與完整指紋"), info([
        ["原始位置", item.path], ["SHA-256", el("code", null, item.fingerprint)],
        ["別名", item.aliases.join("、")],
      ])),
      button("返回清單", "ghost back", () => $("results").querySelector('[aria-pressed="true"]').focus()))
  );
  if (focus && matchMedia("(max-width: 920px)").matches) panel.focus();
}

function listRow(item) {
  const row = button("", "list-row", () => showDetail(item, true));
  row.dataset.id = item.id;
  row.append(el("span", "tile", icon("doc")),
    el("span", "row-body",
      el("strong", null, item.name),
      el("span", "summary", item.description),
      el("span", "meta", item.source, el("span", "sep", "·"), category(item.category),
        item.pending ? el("span", "badge pending", "待確認") : null)),
    status(item));
  return row;
}

function tree(categories) {
  const keys = new Set();
  for (const path of categories) {
    const parts = path.split("/");
    parts.forEach((_, i) => keys.add(parts.slice(0, i + 1).join("/")));
  }
  return [...keys].sort();
}

export function catalog() {
  const review = page === "review";
  let offset = 0, rows = [];
  const selected = () => rows.filter(row => row.box.checked);
  const sync = () => {
    const n = selected().length;
    $("all").disabled = !rows.length;
    $("all").checked = n > 0 && n === rows.length;
    $("all").indeterminate = n > 0 && n < rows.length;
    $("selected").textContent = "已選 " + n + " 項";
    $("skip").disabled = $("accept").disabled = n === 0;
  };
  if (review) {
    $("all").onchange = () => {
      for (const { box } of rows) box.checked = $("all").checked;
      sync();
    };
    for (const action of ["accept", "skip"]) {
      $(action).onclick = () => run(() => preview(selected().map(row => row.change(action))));
    }
  }
  const filters = ["source", "category", "tag"];
  const reload = async () => {
    const data = await api("search", {
      query: $("query").value, source: $("source").value,
      category: $("category").value, tag: $("tag").value, pending: review, offset,
    });
    if (offset && !data.items.length) {
      offset = 0;
      return reload();
    }
    rev(data.revision);
    const fill = (id, options, title) => selectOptions($(id), ["", ...options], $(id).value,
      v => v ? (id === "category" ? category(v) : v) : title);
    fill("source", data.sources, "所有來源");
    fill("category", tree(data.categories), "所有分類");
    fill("tag", data.tags, "所有標籤");
    $("count").textContent = data.total + " 筆";
    const list = $("results");
    if (review) {
      rows = data.items.map(item => reviewRow(item, sync));
      list.replaceChildren(...rows.map(r => r.row));
      sync();
    } else {
      list.replaceChildren(...data.items.map(listRow));
      if (data.items.length) showDetail(data.items[0]);
      $("detail").hidden = !data.items.length;
    }
    if (!data.items.length) {
      const filtered = [...filters, "query"].some(id => $(id).value);
      list.append(filtered ? empty("找不到符合的技能", "請清除篩選條件或換個用詞。") :
        review ? empty("目前沒有待確認項目", "新建議會在下次掃描後出現在這裡。") :
        empty("技能庫目前是空的", "請先在專案中執行 skill-router scan，完成後按重新整理。"));
    }
    const end = offset + data.items.length;
    $("pagination").hidden = data.total <= 25;
    $("range").textContent = (offset + 1) + " – " + end + " / " + data.total;
    $("prev").disabled = offset === 0;
    $("next").disabled = end >= data.total;
  };
  const first = () => run(() => { offset = 0; return reload(); });
  $("filters").onsubmit = e => { e.preventDefault(); first(); };
  $("filters").onreset = e => {
    e.preventDefault();
    for (const id of [...filters, "query"]) $(id).value = "";
    first();
  };
  for (const field of filters) $(field).onchange = first;
  for (const key of ["prev", "next"]) {
    $(key).onclick = () => run(async () => {
      offset += key === "next" ? 25 : -25;
      await reload();
      $("filters").scrollIntoView({ block: "start" });
    });
  }
  return reload;
}
