// Workspace transitions and restoring the last viewed selection.
import { refreshBuild, showBuild } from "./build.js";
import { api, scoped } from "./client.js";
import { area, button, el, label, select, toggle } from "./dom.js";
import { leaveFile, openFile, refreshOutline } from "./files.js";
import { basename } from "./labels.js";
import { refreshHistory, renderFilePicker, renderNav, renderRecent, updateStatus } from "./navigation.js";
import { matchingPDF, setView } from "./preview.js";
import { navigateSelection, renderScope } from "./scope.js";
import { selectClaim, selectCurrentFile, selectStandaloneProof } from "./selection.js";
import { beginWorkspace, buffer, desk, dirty, jobs, pdf, scope, trackedSource } from "./state.js";
import { loadTask } from "./tasks.js";

export async function showWelcome() {
  if (!(await leaveFile())) return;
  const epoch = beginWorkspace(null);
  localStorage.removeItem("polya:active");
  for (const id of ["desk", "main", "options"]) toggle(id, false);
  toggle("welcome", true);
  label("project", "数学论文润色");
  const recent = await api("/api/workspaces");
  if (desk.epoch !== epoch) return;
  desk.recent = recent;
  renderRecent();
}

let openingWorkspace = false;

export async function openWorkspace(path = undefined, kind = "folder") {
  if (openingWorkspace || !desk.session) return;
  openingWorkspace = true;
  for (const id of ["pick-folder", "pick-file", "example", "multi-example", "open"]) button(id).disabled = true;
  try {
    if (path === undefined) {
      label("pick-" + kind, kind === "file" ? "正在选择 TeX 文件…" : "正在选择文件夹…");
      try {
        const selection = await api("/api/pick-folder", "POST", kind === "file" ? { kind } : {});
        if (!selection.path) return;
        path = selection.path;
      } catch (error) {
        el("manual-path").setAttribute("open", "");
        throw error;
      }
    }
    const data = await api("/api/workspaces", "POST", { path });
    await enter(data, /\.tex$/i.test(path));
  } finally {
    openingWorkspace = false;
    label("pick-folder", "选择文件夹…");
    label("pick-file", "选择 TeX 文件…");
    button("pick-folder").disabled = button("pick-file").disabled = button("open").disabled = false;
    button("example").disabled = !desk.session.dini_example;
    button("multi-example").disabled = !desk.session.example;
  }
}

export async function enter(w, explicitFile = false) {
  area("instructions").value = "";
  const example = [desk.session.dini_example, desk.session.example].includes(w.path);
  select("provider").options[0].hidden = !example;
  select("provider").value = example ? "demo" : desk.session.real_provider;
  el("scope-options").removeAttribute("open");
  const epoch = beginWorkspace(w);
  const entrySelection = scope.version;
  localStorage.setItem("polya:active", w.id);
  label("project", basename(w.path));
  el("project").title = w.path;
  label("document-name", "源文件");
  el("sync-alert").hidden = true;
  toggle("welcome", false);
  for (const id of ["desk", "main", "options"]) toggle(id, true);
  const entryFiles = await api(scoped("files", w));
  if (epoch !== desk.epoch) return;
  desk.files = entryFiles;
  renderFilePicker();
  const entryPrefs = await api(scoped("preferences", w));
  if (epoch !== desk.epoch) return;
  desk.prefs = entryPrefs;
  if (w.main_id) {
    await refreshOutline(epoch);
    if (epoch !== desk.epoch) return;
    await refreshBuild(epoch);
    if (epoch !== desk.epoch) return;
    const focused = desk.files.find(f => f.id === w.focus_id && desk.outline.files.includes(f.id)) || trackedSource();
    const fragment = focused && !focused.main_candidate;
    if (fragment) desk.nav = "files";
    const showPDF = !fragment && ((pdf.build.pdf_url && !pdf.build.stale) || (!pdf.build.pdf_url && matchingPDF()));
    await openFile(focused?.id || w.main_id, null, null, showPDF ? "pdf" : "reader");
    if (epoch !== desk.epoch) return;
    await refreshHistory(epoch);
    const saved = sessionStorage.getItem("polya:task:" + w.id + ":" + w.main_id);
    if (epoch !== desk.epoch || scope.version !== entrySelection) return;
    const savedTask = !explicitFile && saved && jobs.history.find(t => t.id === saved);
    if (savedTask && (!fragment || savedTask.targets.every(t => t.file_id === focused.id))) {
      await loadTask(saved, true);
    } else if (fragment) {
      selectCurrentFile();
    } else if (desk.outline.default_proof?.length) {
      // Opening a file selects its only proof locally, without a model request.
      if (desk.outline.claims.length) selectClaim(desk.outline.claims[0], true);
      else selectStandaloneProof(desk.outline.unassigned_proofs);
    }
  } else {
    desk.nav = "files";
    renderNav();
    renderScope();
    setView("source");
  }
  updateScreen();
}

function updateScreen() {
  setView(desk.view);
  renderNav();
  renderScope();
  showBuild();
  updateStatus();
}

export async function chooseFile(id) {
  const entry = desk.files.find(f => f.id === id);
  if (!entry || buffer.switching) return;
  const epoch = desk.epoch;
  // The user can cancel the unsaved-edit dialog without losing a selection.
  if (buffer.file?.id !== id && dirty() && !(await leaveFile())) return;
  if (epoch !== desk.epoch) return;
  // Changing the index also changes the claim IDs, preferences and revision.
  // Never send a range from one index to a task in the next.
  if (entry.kind === "tex" && (id !== desk.workspace.focus_id || !desk.outline?.files.includes(id))) {
    buffer.switching = true;
    select("main").disabled = true;
    renderScope();
    try {
      const w = await api("/api/workspaces/" + desk.workspace.id, "PATCH", { file_id: id });
      if (epoch !== desk.epoch) return;
      if (w.main_id !== desk.workspace.main_id) {
        await enter(w, true);
        return;
      }
      desk.workspace = w;
    } finally {
      buffer.switching = false;
      select("main").disabled = false;
      if (desk.workspace && desk.outline) renderScope();
    }
  }
  return navigateSelection(async current => {
    await openFile(id, null, null, null, true);
    if (!current() || (id !== buffer.file?.id && id !== buffer.selectedResource)) return;
    if (entry.kind === "tex" && !scope.keptRanges.length && !dirty() && !buffer.external) {
      selectCurrentFile();
      return;
    }
    scope.labelTarget = scope.keptRanges.length ? "已追加的润色目标" : "";
    renderNav();
  });
}
