import { $, agents, api, current, historyDialog, page, run, selectOptions } from "./ui.js";
import { catalog } from "./catalog.js";
import { benchmark, settings, simulate } from "./controls.js";

function theme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("theme").setAttribute("aria-pressed", String(dark));
}

function switchContext() {
  sessionStorage.setItem("sr.context", JSON.stringify({
    project: $("project").value, agent: $("agent").value,
  }));
  location.reload();
}

theme(localStorage.getItem("sr.theme") === "dark" ||
  (!localStorage.getItem("sr.theme") && matchMedia("(prefers-color-scheme: dark)").matches));
$("theme").onclick = () => {
  theme(document.documentElement.dataset.theme !== "dark");
  localStorage.setItem("sr.theme", document.documentElement.dataset.theme);
};
$("close").onclick = () => $("dialog").close();
$("history").onclick = () => run(historyDialog);
$("refresh").onclick = () => run(() => current.reload());
run(async () => {
  const context = await api("context");
  const saved = JSON.parse(sessionStorage.getItem("sr.context") || "{}");
  const projects = [...new Set([context.project, ...context.projects])];
  current.project = projects.includes(saved.project) ? saved.project : context.project;
  current.agent = context.agents.includes(saved.agent) ? saved.agent : context.agent;
  const folder = path => path.split(/[\\/]/).at(-1) || path;
  const pathLabel = path => projects.some(other => other !== path && folder(other) === folder(path))
    ? path : folder(path);
  selectOptions($("project"), projects, current.project, pathLabel);
  selectOptions($("agent"), context.agents, current.agent, name => agents[name] || name);
  $("project").title = current.project;
  $("project").onchange = $("agent").onchange = switchContext;
  current.reload = { library: catalog, review: catalog, benchmark, settings, simulate }[page]();
  await current.reload();
});
