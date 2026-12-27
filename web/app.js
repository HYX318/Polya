import {composeDraft, revertedPatches, isSelectable} from "./draft.js";
import {escaped as h, cleanLines, updateRaw, byteOffset, displayOffset, fileTreeRows, revealFile, paragraphSourceRanges, sameRanges, taskInScope, targetLocation} from "./source.js";

import {comparisonHTML, watchComparisons} from "./comparison.js";
import {renderManuscript} from "./reader.js";

/** @typedef {import("./contracts").ReviewTask} ReviewTask */
/** @typedef {import("./contracts").SourceRange} SourceRange */
/** @typedef {import("./contracts").Workspace} Workspace */
/** @typedef {import("./contracts").FileEntry} FileEntry */
/** @typedef {import("./contracts").Outline} Outline */
const el = id => document.getElementById(id);
const input = id => /** @type {HTMLInputElement} */ (el(id));
const select = id => /** @type {HTMLSelectElement} */ (el(id));
const area = id => /** @type {HTMLTextAreaElement} */ (el(id));
const button = id => /** @type {HTMLButtonElement} */ (el(id));
const toggle = (id, visible) => {
  el(id).hidden = !visible;
};
const html = (id, markup) => {
  el(id).innerHTML = markup;
};
const label = (id, txt) => {
  el(id).textContent = txt;
};
const editor = area("editor");
const dialog = /** @type {HTMLDialogElement} */ (el("dialog"));
const reviewMode = "polish";
const providerNames = {demo: "离线演示", codex: "Codex CLI", openai: "OpenAI API"};
const statuses = {
  queued: "排队中",
  running: "执行中",
  revising: "修订中",
  waiting_author: "等待作者回复",
  completed: "已完成",
  partial: "部分完成",
  failed: "失败",
  cancelled: "已取消",
  ready: "待写回",
  decision: "需作者决定",
  blocked: "不可应用",
  edited: "改文待复核",
  accepted: "已接受",
  rejected: "已拒绝",
  searched: "已检索",
  unavailable: "不可用",
  disabled: "已关闭",
  pending: "待处理"
};
const zh = s => statuses[s] || s;
const pending = t => t && ["queued", "running", "revising", "waiting_author"].includes(t.status);
const scopeUpgradeNote = "请重新启动 python3 polya.py，刷新页面后使用自动润色。";
const needsReviewServer = () => !session?.math_writing || !session.independent_polish_review;
const basename = p => String(p || "").split("/").filter(Boolean).pop() || "/";
let session, ws = /** @type {Workspace} */ (null), files = /** @type {FileEntry[]} */ ([]),
             outline = /** @type {Outline} */ (null);
let file = null, base = "", raw = "", revision = "", external = null, nav = "outline",
    view = "reader", claim = null;
let activeRanges = [], keptRanges = [], labelTarget = "", task = /** @type {ReviewTask} */ (null),
    history = [], changes = [], build = /** @type {import("./contracts").Build} */ ({}),
    prefs = /** @type {import("./contracts").Preferences} */ ({});
let recent = [], polling = false, noticeTimer, appEpoch = 0, loadNo = 0, activePdf = "",
    shownPDF = "", deferSelection = false, pollCount = 0, submitting = false;
let selectedResource = "",
    seenTaskVersion = "", building = false, frozenOutlineRevision = "";
const expandedFolders = new Set();
let readingSelection = null;
let readerRequest = 0;
let readerKey = "";
let mainPreamble = null;
let readerLocations = [];
let selectedParagraphs = [];
let selectionVersion = 0, selecting = false, switchingFile = false, wholeSelected = false, openedTaskId = "";


const scoped = (path, w = ws) => "/api/workspaces/" + encodeURIComponent(w.id) + "/" + path;
const fileURL = (f) => scoped("raw/" + encodeURIComponent(f));
const dirty = () => !!file && raw !== base;
function message(text, bad = false) {
  label("notice", text);
  el("notice").classList.toggle("problem", bad);
  toggle("notice", true);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => toggle("notice", false), bad ? 9500 : 4000);
}
async function api(url, method = "GET", body = undefined) {
  const res = await fetch(url, {
    method,
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(method !== "GET" ? {"X-Polya-Token": session?.token || ""} : {})
    },
    ...(body !== undefined ? {body: JSON.stringify(body)} : {})
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw Object.assign(
        new Error(data.message || data.error?.message || data.detail || data.error || "请求失败"),
        {status: res.status});
  }
  return data;
}
const run = fn => Promise.resolve().then(fn).catch(e => message(e.message || String(e), true));
function modal(title, body, actions = [["关闭", "close"]]) {
  if (dialog.open)
    dialog.close();
  label("dialog-title", title);
  html("dialog-body", body);
  html(
      "dialog-actions",
      actions
          .map(
              ([name, key], i) => `<button type="button" data-value="${h(key)}" class="${
                  i === actions.length - 1 ? "primary" : ""}">${h(name)}</button>`)
          .join(""));
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise(
      resolve => dialog.addEventListener("close", () => resolve(dialog.returnValue), {once: true}));
}
el("dialog-actions").onclick = e => {
  const b = /** @type {HTMLElement} */ (e.target).closest("button");
  if (b)
    dialog.close(b.dataset.value);
};
button("close-dialog").onclick = () => dialog.close();
el("dialog-form").onsubmit = e => e.preventDefault();

async function leaveFile() {
  if (!dirty())
    return true;
  const result = await modal(
      "当前文件尚未保存", `<p>${h(file.path)} 有本地修改。</p>`,
      [["继续编辑", "cancel"], ["舍弃本次编辑", "discard"], ["保存后继续", "save"]]);
  if (result === "save") {
    await saveFile();
    return !dirty();
  }
  return result === "discard";
}
async function showWelcome() {
  if (!await leaveFile())
    return;
  appEpoch++;
  loadNo++;
  file = null;
  raw = base = "";
  ws = null;
  task = null;
  localStorage.removeItem("polya:active");
  for (const id of ["desk", "main", "options"]) toggle(id, false);
  toggle("welcome", true);
  label("project", "数学论文润色");
  recent = await api("/api/workspaces");
  renderRecent();
}
function renderRecent() {
  html(
      "recents",
      recent.length ? recent
                          .map(
                              w => `<div class="recent-row"><button data-recent="${h(w.id)}"><b>${
                                  h(basename(w.path))}</b><small>${
                                  h(w.path)}</small></button><button data-forget="${
                                  h(w.id)}" aria-label="移除 ${
                                  h(basename(w.path))} 的最近记录">移除</button></div>`)
                          .join("") :
                      "<p class=\"small\">尚无最近打开的项目。</p>");
}
let openingWorkspace = false;
async function openWorkspace(path = undefined, kind = "folder") {
  if (openingWorkspace || !session)
    return;
  openingWorkspace = true;
  for (const id of ["pick-folder", "pick-file", "example", "multi-example", "open"]) button(id).disabled = true;
  try {
    if (path === undefined) {
      label("pick-" + kind, kind === "file" ? "正在选择 TeX 文件…" : "正在选择文件夹…");
      try {
        const selection = await api("/api/pick-folder", "POST", kind === "file" ? {kind} : {});
        if (!selection.path) return;
        path = selection.path;
      } catch (error) {
        el("manual-path").setAttribute("open", "");
        throw error;
      }
    }
    const data = await api("/api/workspaces", "POST", {path});
    await enter(data, /\.tex$/i.test(path));
  } finally {
    openingWorkspace = false;
    label("pick-folder", "选择文件夹…");
    label("pick-file", "选择 TeX 文件…");
    button("pick-folder").disabled = button("pick-file").disabled = button("open").disabled = false;
    button("example").disabled = !session.dini_example;
    button("multi-example").disabled = !session.example;
  }
}
function trackedSource() {
  return files.find(f => f.id === ws?.main_id);
}
function updateFilePicker() {
  const current = file?.kind === "tex" ? file : trackedSource();
  select("main").value = current?.id || "";
  const root = trackedSource();
  select("main").title = (current?.path || "") +
      (root?.main_candidate && root.id !== current?.id ? " · 主文件 " + root.path : "");
  toggle("current-file", file?.kind === "tex");
}
function updateFileButton() {
  button("current-file").disabled = selecting || switchingFile || submitting || dirty() || !!external ||
      !outline?.whole.some(r => r.file_id === file?.id);
}
function renderFilePicker() {
  const sources = files.filter(f => f.kind === "tex");
  const group = (label, entries) => entries.length ?
      '<optgroup label="' + label + '">' + entries.map(f =>
          '<option value="' + h(f.id) + '">' + h(f.path) + '</option>').join("") + '</optgroup>' : "";
  html("main", group("主文件", sources.filter(f => f.main_candidate)) +
       group("其他 TeX 文件", sources.filter(f => !f.main_candidate)));
  updateFilePicker();
}
async function enter(w, explicitFile = false) {
  area("instructions").value = "";
  const example = [session.dini_example, session.example].includes(w.path);
  select("provider").options[0].hidden = !example;
  select("provider").value = example ? "demo" : session.real_provider;
  el("scope-options").removeAttribute("open");
  const epoch = ++appEpoch;
  const entrySelection = ++selectionVersion;
  selecting = wholeSelected = false;
  openedTaskId = "";
  loadNo++;
  if (ws?.id !== w.id) expandedFolders.clear();
  ws = w;
  file = null;
  task = null;
  base = raw = revision = "";
  external = null;
  claim = null;
  activeRanges = [];
  keptRanges = [];
  frozenOutlineRevision = "";
  activePdf = shownPDF = "";
  selectedResource = "";
  nav = "outline";
  view = "reader";
  readingSelection = null;
  readerKey = "";
  readerRequest++;
  labelTarget = "";
  outline = null;
  history = [];
  changes = [];
  build = {};
  localStorage.setItem("polya:active", w.id);
  label("project", basename(w.path));
  el("project").title = w.path;
  label("document-name", "源文件");
  el("sync-alert").hidden = true;
  toggle("welcome", false);
  for (const id of ["desk", "main", "options"]) toggle(id, true);
  const entryFiles = await api(scoped("files", w));
  if (epoch !== appEpoch)
    return;
  files = entryFiles;
  renderFilePicker();
  const entryPrefs = await api(scoped("preferences", w));
  if (epoch !== appEpoch)
    return;
  prefs = entryPrefs;
  if (w.main_id) {
    await refreshOutline(epoch);
    if (epoch !== appEpoch) return;
    await refreshBuild(epoch);
    if (epoch !== appEpoch) return;
    const focused = files.find(f => f.id === w.focus_id && outline.files.includes(f.id)) || trackedSource();
    const fragment = focused && !focused.main_candidate;
    if (fragment) nav = "files";
    const showPDF = !fragment && ((build.pdf_url && !build.stale) || (!build.pdf_url && matchingPDF()));
    await openFile(focused?.id || w.main_id, null, null, showPDF ? "pdf" : "reader");
    if (epoch !== appEpoch) return;
    await refreshHistory(epoch);
    const saved = sessionStorage.getItem("polya:task:" + w.id + ":" + w.main_id);
    if (epoch !== appEpoch || selectionVersion !== entrySelection) return;
    const savedTask = !explicitFile && saved && history.find(t => t.id === saved);
    if (savedTask && (!fragment || savedTask.targets.every(t => t.file_id === focused.id))) {
      await loadTask(saved, true);
    } else if (fragment) {
      selectCurrentFile();
    } else if (outline.default_proof?.length) {
      // Opening a file selects its only proof locally, without a model request.
      if (outline.claims.length) selectClaim(outline.claims[0], true);
      else selectStandaloneProof(outline.unassigned_proofs);
    }
  } else {
    nav = "files";
    renderNav();
    renderScope();
    setView("source");
  }
  updateScreen();
}
async function refreshOutline(epoch = appEpoch) {
  const o = await api(scoped("outline"));
  if (epoch !== appEpoch)
    return;
  const changed = outline && o.revision !== outline.revision;
  outline = o;
  if (typeof o.reading_preamble === "string") {
    mainPreamble = {id: ws.main_id, revision: o.revision, text: o.reading_preamble};
  } else if (mainPreamble?.id !== ws.main_id || mainPreamble?.revision !== o.revisions[ws.main_id]) {
    const source = await api(scoped("files/" + encodeURIComponent(ws.main_id)));
    if (epoch !== appEpoch) return;
    const begin = source.text.search(/\\begin\s*\{document\}/);
    mainPreamble = {id: ws.main_id, revision: source.revision,
                    text: begin < 0 ? "" : source.text.slice(0, begin)};
  }
  if (changed) {
    if (activeRanges.length || keptRanges.length) {
      activeRanges = [];
      keptRanges = [];
      labelTarget = "";
      claim = null;
      message("原稿已更新，请重新选择润色范围。");
    }
  }
  if (changed && readingSelection) {
    const c = o.claims.find(c => c.id === readingSelection.claimId);
    readingSelection = c ? claimReading(c) : null;
    readerKey = "";
  }
  if (view === "reader") renderReader();
  renderNav();
  renderScope();
}
function claimTitle(c) {
  const prefix = c.kind.charAt(0).toUpperCase() + c.kind.slice(1);
  const title = c.title || c.label;
  return prefix + (c.number ? " " + c.number : "") +
      (title && title !== c.kind + "（无标签）" ? " · " + title : "");
}
function navRow(action, id, title, detail = "", active = false) {
  return `<button class="nav-button ${active ? "active" : ""}" data-action="${action}" data-id="${
      h(id)}"><strong>${h(title)}</strong>${detail ? `<small>${h(detail)}</small>` : ""}</button>`;
}
function renderNav() {
  const tabs = el("navtabs").querySelectorAll("button");
  tabs.forEach(b => b.classList.toggle("active", b.dataset.nav === nav));
  let contents = "";
  if (nav === "files") {
    for (const row of fileTreeRows(files, expandedFolders)) {
      const entry = row.file;
      const opened = expandedFolders.has(row.path);
      const active = entry && (entry.id === file?.id || entry.id === selectedResource);
      const action = entry ? 'data-action="file"' :
          `data-action="folder" aria-expanded="${opened}"`;
      const icon = entry ? "" : (opened ? "▾" : "▸");
      contents += `<button class="nav-button file-tree-row${active ? " active" : ""}" ${action}
        data-id="${h(entry ? entry.id : row.path)}" title="${h(row.path)}" style="--depth:${row.depth}">
        <span aria-hidden="true">${icon}</span><strong>${h(row.name)}</strong>
        ${entry?.id === ws?.main_id ? (entry.main_candidate ? "<small>主文件</small>" : "<small>独立文件</small>") : ""}</button>`;
    }
  }
  if (nav === "outline" && outline) {
    if (outline.sections.length)
      contents += "<div class=\"nav-title\">章节</div>" +
          outline.sections.map((r, i) => navRow("section", i, r.title || r.path)).join("");
    if (outline.claims.length) contents += "<div class=\"nav-title\">定理与环境</div>" +
        outline.claims
            .map(
                c => navRow(
                    "claim", c.id, claimTitle(c),
                    c.label && c.title !== c.label ? c.label : (c.statement[0]?.path || ""),
                    claim?.id === c.id))
            .join("");
    if (outline.equations.length) contents += `<details><summary>公式标签 · ${outline.equations.length}</summary>${outline.equations.map((r, i)=>navRow("equation", i, r.label, r.path+":"+r.line)).join("")}</details>`;
    if (outline.unassigned_proofs?.length)
      contents += '<div class="nav-title">' + (outline.claims.length ? "未归属证明" : "证明") + '</div>' +
          outline.unassigned_proofs
              .map((r, i) => navRow("unassigned", i, r.title || "证明", r.path + ":" + r.line))
              .join("");
    if (outline.warnings.length)
      contents += `<details><summary>索引提示 · ${
          outline.warnings.length}</summary><ul class="target-list">${
          outline.warnings.map(w => `<li>${h(w)}</li>`).join("")}</ul></details>`;
  }
  if (nav === "bib")
    contents =
        outline?.bibliography.map((b, i) => navRow("bib", i, b.key || b.title || "文献", b.path))
            .join("") ||
        "";
  if (nav === "history") {
    const shown = visibleTask();
    contents = "<div class=\"nav-title\">润色记录</div>" +
        history
            .map(
                t => navRow(
                    "task", t.id, taskScopeTitle(t), (t.provider === "demo" ? "离线示例 · " : "") + zh(t.status) +
                    (t.targets[0] ? " · " + targetLocation(t.targets[0]) : ""), shown?.id === t.id))
            .join("");
    if (changes.length)
      contents += "<div class=\"nav-title\">写回记录</div>" +
          changes
              .map(
                  c => `<div class="result-card"><b>${h(c.id.slice(0, 10))}</b><p class="compact">${
                      h(c.time ? new Date(c.time / 1e6).toLocaleString() :
                                 c.status || "已写回")}</p>${undoButton(c)}</div>`)
              .join("");
  }
  html("navlist", contents || "<div class=\"empty\">暂无条目</div>");
}
async function refreshHistory(epoch = appEpoch) {
  const w = ws;
  const [tasks, log] = await Promise.all([api(scoped("tasks", w)), api(scoped("changes", w))]);
  if (epoch !== appEpoch)
    return;
  history = tasks;
  changes = log;
  renderNav();
}
function undoButton(c) {
  if (c.undo_of)
    return "<span class=\"small\">撤销记录</span>";
  return c.undone || changes.some(x => x.undo_of === c.id && x.status === "committed") ||
          ["undone", "reverted"].includes(c.status) ?
      "<span class=\"small\">已撤销</span>" :
      `<button data-action="undo-change" data-id="${h(c.id)}">撤销此修改</button>`;
}
function updateGutter() {
  label(
      "gutter", Array.from({length: editor.value.split("\n").length}, (_, i) => i + 1).join("\n"));
  el("gutter").scrollTop = editor.scrollTop;
}
function setDocument(f, src) {
  file = f;
  base = raw = src.text;
  revision = src.revision;
  external = null;
  editor.value = cleanLines(raw);
  editor.readOnly = false;
  updateGutter();
  toggle("sync-alert", false);
  updateStatus();
}
async function openFile(id, r = null, selection = null, preferredView = null, leaveConfirmed = false) {
  const f = files.find(f => f.id === id);
  if (!f)
    return;
  const ticket = ++loadNo, epoch = appEpoch;
  if (!leaveConfirmed && file?.id !== id && !await leaveFile())
    return;
  if (ticket !== loadNo || epoch !== appEpoch) return;
  const ext = f.path.split(".").pop().toLowerCase();
  if (["pdf", "eps", "png", "jpg", "jpeg"].includes(ext)) {
    file = null;
    base = raw = revision = "";
    external = null;
    selectedResource = id;
    readingSelection = null;
    toggle("selection-bar", false);
    toggle("sync-alert", false);
    if (ext === "pdf") {
      activePdf = id;
      setView("pdf");
    } else {
      html(
          "resource",
          ext === "eps" ? "<p>EPS 文件可用作编译资源。此处提供原文件。</p>" :
                          `<img src="${fileURL(id)}" alt="${h(f.path)}">`);
      el("resource")
          .insertAdjacentHTML(
              "beforeend",
              `<div><a download href="${fileURL(id)}">下载 ${h(basename(f.path))}</a></div>`);
      setView("source");
    }
  } else {
    if (file?.id !== id) {
      const src = await api(scoped("files/" + encodeURIComponent(id)));
      if (ticket !== loadNo || epoch !== appEpoch)
        return;
      setDocument(f, src);
    }
    selectedResource = "";
    readingSelection = selection || (r ? {title: r.title || f.path, ranges: [r]} : null);
    setView(preferredView || (view === "source" || view === "split" ? view : "reader"));
    if (r) {
      if (dirty()) {
        message("请先保存当前编辑以定位冻结的范围。", true);
        return;
      }
      const a = displayOffset(raw, r.start), b = displayOffset(raw, r.end);
      deferSelection = true;
      editor.setSelectionRange(a, b);
      editor.scrollTop = Math.max(
          0,
          (editor.value.slice(0, a).split("\n").length - 3) *
              parseFloat(getComputedStyle(editor).lineHeight));
      el("gutter").scrollTop = editor.scrollTop;
      toggle("selection-bar", false);
      setTimeout(() => {
        deferSelection = false;
      }, 80);
    }
  }
  if (el("mobile-reader")) input("mobile-reader").checked = true;
  label("document-name", f.path);
  revealFile(f.path, expandedFolders);
  updateFilePicker();
  updateStatus();
  renderNav();
}
function updateStatus() {
  label("save-status", external ? "外部冲突" : dirty() ? "未保存" : file ? "已保存" : "");
  el("save-status").classList.toggle("dirty", dirty());
  button("save").disabled = !dirty();
  button("find").disabled = !file;
  updateFileButton();
  const p = editor.value.slice(0, editor.selectionStart), lines = p.split("\n");
  label(
      "cursor", file ? `Ln ${lines.length} · Col ${[...lines[lines.length - 1]].length + 1}` : "");
}
async function saveFile() {
  if (!file || !dirty())
    return;
  if (external) {
    await resolveConflict();
    return;
  }
  const id = file.id, submitted = raw, epoch = appEpoch;
  let saved;
  try {
    saved = await api(scoped("files/" + id), "PUT", {text: submitted, revision});
  } catch (err) {
    if (err.status === 409) {
      await syncSource();
      if (external) {
        await resolveConflict();
        return;
      }
    }
    throw err;
  }
  if (epoch !== appEpoch || file?.id !== id)
    return;
  base = submitted;
  revision = saved.revision;
  external = null;
  updateStatus();
  await refreshOutline();
  message("已保存源文件");
}
async function syncSource() {
  if (!file || !ws)
    return;
  const epoch = appEpoch, id = file.id, oldRev = revision;
  const src = await api(scoped("files/" + id));
  if (epoch !== appEpoch || file?.id !== id || revision !== oldRev || src.revision === revision)
    return;
  if (dirty()) {
    external = src;
    html("sync-alert", "<b>磁盘上的文件已更改。</b> <button id=\"merge\">比较并合并</button>");
    toggle("sync-alert", true);
    button("merge").onclick = () => run(resolveConflict);
    updateStatus();
  } else {
    const scroll = editor.scrollTop, caret = editor.selectionStart;
    setDocument(file, src);
    editor.setSelectionRange(caret, caret);
    editor.scrollTop = scroll;
    await refreshOutline(epoch);
  }
}
async function resolveConflict() {
  if (!external)
    return;
  const ext = external, oldLocal = raw;
  const action = await modal(
      "外部修改冲突",
      `<label>磁盘版本</label><textarea readonly rows="5">${
          h(ext.text)}</textarea><label for="merged">合并结果（初始为本地编辑）</label><textarea id="merged" rows="7">${
          h(raw)}</textarea>`,
      [["返回", "cancel"], ["采用磁盘版本", "disk"], ["保留合并结果", "merge"]]);
  if (action === "disk") {
    setDocument(file, ext);
    await refreshOutline();
  }
  if (action === "merge") {
    const merged = updateRaw(oldLocal, area("merged").value);
    setDocument(file, ext);
    raw = merged;
    editor.value = cleanLines(raw);
    updateGutter();
    updateStatus();
    message("合并内容已放回编辑器，按保存写入。");
  }
}
function readerRefs() {
  return Object.fromEntries((outline?.claims || []).filter(c => c.label && c.number)
      .map(c => [c.label, c.number]));
}
function readerOptions(snapshot = null) {
  if (snapshot?.reading_format) return snapshot.reading_format;
  if (snapshot && (snapshot.stale || snapshot.main_id !== ws?.main_id)) return {};
  return {refs: readerRefs(), preamble: mainPreamble?.id === ws?.main_id ? mainPreamble.text : ""};
}
function claimReading(c) {
  return {title: claimTitle(c), ranges: [...c.statement, ...c.proofs], claimId: c.id};
}
function matchingPDF() {
  const master = files.find(f => f.id === ws?.main_id);
  if (!master) return null;
  const name = master.path.replace(/\.tex$/i, ".pdf");
  return files.find(f => f.path === name);
}
function renderReader() {
  if (view !== "reader") return;
  const pane = el("reader-pane");
  if (!file || !ws) {
    readerRequest++;
    readerKey = "";
    readerLocations = [];
    pane.textContent = "从大纲中选择要阅读的章节或定理。";
    return;
  }
  const selection = dirty() ? null : readingSelection;
  const isFullPaper = !selection && !dirty() && file.id === ws.main_id;
  const key = JSON.stringify([appEpoch, file.id, revision, outline?.revision, selection,
                              mainPreamble?.revision, readerRefs(), dirty() ? raw : null]);
  if (readerKey === key) return;
  readerKey = key;
  readerLocations = [];
  selectedParagraphs = [];
  toggle("selection-bar", false);
  const request = ++readerRequest;
  const documentFile = file;
  const localText = raw;
  const localRevision = revision;
  const options = readerOptions();
  const ranges = selection?.ranges || (isFullPaper && outline?.reading_order) || [];
  const heading = selection?.title || documentFile.path;
  const show = (source, locations) => {
    if (readerRequest !== request || view !== "reader") return;
    readerLocations = locations;
    pane.innerHTML = `<article class="paper-sheet"><header class="reading-heading"><h1 class="reader-title">${h(heading)}</h1></header>${renderManuscript(source, options)}</article>`;
    pane.scrollTop = 0;
  };
  if (!ranges.length) {
    show(localText, [{from:0, to:localText.length, text:localText, start:0, line:1,
                      file_id:file.id, path:file.path, revision}]);
    return;
  }
  // Only read the files containing these ranges. Keep disjoint proof blocks separate.
  pane.innerHTML = '<p class="empty">正在读取原文…</p>';
  const epoch = appEpoch;
  const load = async () => {
    const sources = new Map();
    const encoder = new TextEncoder();
    await Promise.all([...new Set(ranges.map(r => r.file_id))].map(async id => {
      const source = id === documentFile.id ? {text: localText, revision: localRevision} :
          await api(scoped("files/" + encodeURIComponent(id)));
      sources.set(id, {bytes: encoder.encode(source.text), revision: source.revision});
    }));
    if (epoch !== appEpoch || readerRequest !== request || view !== "reader") return;
    const decoder = new TextDecoder("utf-8", {fatal:true, ignoreBOM:true});
    const locations = [];
    let offset = 0;
    const parts = ranges.map((r, i) => {
      const source = sources.get(r.file_id);
      if (source.revision !== r.revision || r.end > source.bytes.length)
        throw new Error("所选段落对应的源版本已更新，请从大纲重新定位。");
      const previous = ranges[i - 1];
      const separate = previous && !isFullPaper && !selection?.section &&
          (previous.kind !== r.kind || (r.kind === "proof" && previous.proof_id !== r.proof_id));
      const separator = separate ? "\n\n" : "";
      offset += separator.length;
      const text = decoder.decode(source.bytes.subarray(r.start, r.end));
      locations.push({...r, from:offset, to:offset + text.length, text});
      offset += text.length;
      return separator + text;
    });
    show(parts.join(""), locations);
  };
  load().catch(error => {
    if (request === readerRequest && view === "reader") {
      pane.textContent = error.message;
      readerKey = "";
    }
  });
}
function setView(v) {
  const previous = view;
  view = v;
  if (v !== previous) { readerKey = ""; readerRequest++; }
  el("views").querySelectorAll("button").forEach(b => {
    b.classList.toggle("active", b.dataset.view === v);
    b.setAttribute("aria-pressed", String(b.dataset.view === v));
  });
  el("source-tools")?.removeAttribute("open");
  const showSource = v === "source" || v === "split";
  toggle("reader-pane", v === "reader");
  toggle("draft-pane", v === "draft");
  toggle("source-pane", showSource);
  toggle("pdf-pane", v === "pdf" || v === "split");
  toggle("diff-pane", v === "diff");
  toggle("text-wrap", !!file);
  toggle("resource", !!selectedResource);
  for (const id of ["find", "save", "cursor"]) toggle(id, showSource && !!file);
  toggle("save-status", (showSource && !!file) || dirty() || !!external);
  if (!showSource) {
    toggle("selection-bar", false);
    toggle("searchbar", false);
  }
  if (v === "reader") renderReader();
  if (v !== "reader") {
    selectedParagraphs = [];
    el("selection-bar").querySelector("span").textContent = "选区";
  }
  toggle("setup", v !== "draft");
  toggle("build-bar", v !== "draft");
  el("scope-options").removeAttribute("open");
  if (v === "draft") renderDraft();
  if (v === "pdf" || v === "split") renderPDF();
  if (v === "diff") renderDiff();
}
function renderPDF() {
  const f = files.find(x => x.id === activePdf) || (!build.pdf_url && matchingPDF());
  const url = f ? fileURL(f.id) : build.pdf_url;
  const stamp = f ?
      "已有 PDF · " + f.path :
      `编译版本 ${String(build.source_revision || "").slice(0, 10)} · ${
          build.pdf_time || build.time || ""}${build.stale ? " · 已过期" : ""}`;
  const key = url + "|" + stamp;
  if (key === shownPDF && el("pdf-pane").firstChild)
    return;
  shownPDF = key;
  html(
      "pdf-pane",
      url ?
          `<div class="pdf-title">${h(stamp)} <a target="_blank" rel="noopener" href="${
              h(url)}">独立打开</a></div><iframe title="稿件 PDF 预览" src="${h(url)}"></iframe>` :
          "<div class=\"empty\">尚无 PDF 预览。可从文件树选择已有 PDF，或编译追踪主文件。</div>");
}
function renderDiff() {
  const current = visibleTask();
  const patches = current?.status === "completed" ? comparedPatches(current) : [];
  html(
      "diff-pane",
      patches.length ? patches
                           .map(
                               (p, i) => `<div><h3 class="section-title">改动 ${i + 1} · ${
                                   h(zh(p.status))}</h3>${diff(p)}</div>`)
                           .join("") :
                       "<p class=\"empty\">当前任务还没有候选修改。</p>");
}
function diff(p) {
  const after = p.after === "" ? '<span class="compact">删除原文</span>' : h(p.after);
  return `<div class="diff-label">原文</div><pre class="diff del" aria-label="原文">${h(p.before)}</pre>
    <div class="diff-label">改文</div><pre class="diff ins" aria-label="改文">${after}</pre>`;
}
function groupedRanges() {
  const all = [...keptRanges, ...activeRanges];
  return [...new Map(all.map(r => [r.id || [r.file_id, r.start, r.end, r.revision].join("/"), r]))
              .values()];
}
function visibleTask() {
  return !selecting && taskInScope(task, openedTaskId, ws?.main_id, frozenOutlineRevision,
                                   chosenRanges()) ? task : null;
}
function changeSelection(resetWhole = true) {
  ++selectionVersion;
  ++taskLoadNo;
  ++loadNo;
  selecting = false;
  if (resetWhole) wholeSelected = false;
  openedTaskId = "";
  if (ws?.main_id) sessionStorage.removeItem("polya:task:" + ws.id + ":" + ws.main_id);
}
async function navigateSelection(action) {
  changeSelection();
  const epoch = appEpoch, version = selectionVersion;
  claim = null;
  activeRanges = [];
  labelTarget = "";
  frozenOutlineRevision = keptRanges.length ? outline?.revision || "" : "";
  selecting = true;
  renderScope();
  const current = () => epoch === appEpoch && version === selectionVersion;
  try {
    await action(current);
  } finally {
    if (current()) {
      selecting = false;
      renderScope();
    }
  }
}
function includesWholePaper(ranges) {
  return wholeSelected && outline && sameRanges(ranges, outline.whole.filter(r => r.end > r.start));
}
function readonlyMode() {
  return /(?:只(?:读|审阅|审查|提建议)|不(?:要)?(?:写回|改稿|改正文))/
          .test(area("instructions").value);
}
function instructionParts() {
  const m =
      area("instructions")
          .value.match(
              /(?:只|仅)(?:修改|改|审查|审)第?\s*([0-9]+(?:\s*[、,，和及]\s*[0-9]+)*)\s*(?:条|段|项|处)/);
  return m ? m[1].split(/\s*[、,，和及]\s*/).map(Number) : [];
}
function chosenRanges() {
  const ins = area("instructions").value;
  let rr = groupedRanges();
  const which = instructionParts();
  if (which.length) {
    if (which.some(n => n < 1 || n > rr.length))
      return [];
    rr = rr.filter((_, i) => which.includes(i + 1));
  }
  if (/(?:不要动|不要改|不动|保留)(?:定理|引理)?陈述/.test(ins)) {
    const protectedRanges = (outline?.claims || []).flatMap(c => c.statement);
    rr = rr.filter(
        r => !protectedRanges.some(
            s => r.file_id === s.file_id && r.start < s.end && s.start < r.end));
  }
  return rr;
}
function renderScope() {
  const parts = claim ?
      (select("part").value === "proof"         ? claim.proofs :
           select("part").value === "statement" ? claim.statement :
                                                  claim.statement.concat(claim.proofs)) :
      [];
  label("target-name", selecting ? "正在定位所选原文…" : labelTarget || "从大纲选择证明，或在正文中划选段落");
  el("target-name").title = labelTarget;
  toggle("part", !!claim);
  toggle("keep-target", !!claim);
  if (claim) {
    html(
        "pieces",
        parts.length ?
            parts
                .map(
                    r => `<label class="check"><input type="checkbox" data-piece="${h(r.id)}" ${
                        activeRanges.some(a => a.id === r.id) ? "checked" :
                                                                ""}><span class="piece">${
                        h(r.title || r.path)} · ${h(r.path)}:${h(r.line)}</span></label>`)
                .join("") :
            "<p class=\"small\">未匹配独立证明。可选取原文，或在大纲中绑定未归属证明。</p>");
    const deps = (claim.refs || [])
                     .map(k => ["引用", k])
                     .concat((claim.referenced_by || []).map(k => ["被引用", k]));
    if (deps.length)
      el("pieces").insertAdjacentHTML(
          "beforeend",
          `<details class="compact"><summary>源码显式引用 · ${deps.length}</summary>${
              deps.map(
                      ([what, k]) => `<button data-action="claim" data-id="${h(k)}">${what} · ${
                          h(k)}</button>`)
                  .join("")}</details>`);
  } else {
    html(
        "pieces",
        activeRanges
            .map(r => `<div class="piece">${h(r.path)} · [${h(r.start)}, ${h(r.end)})</div>`)
            .join(""));
  }
  toggle("kept-targets", !!keptRanges.length);
  if (keptRanges.length)
    html("kept-targets", "已追加 " + h(keptRanges.map(r => (r.title || r.path) + " · " + r.path + ":" + r.line).join("、")) +
         ' <button data-action="clear-kept">清空追加</button>');
  const rr = chosenRanges();
  const whole = includesWholePaper(rr);
  const selectedFile = !whole && rr.length === 1 && rr[0].kind === "file";
  const root = trackedSource();
  updateFileButton();
  label("whole", outline?.whole.length > 1 ? "选择全文（含引入文件）" : "选择全文");
  const provider = select("provider").value;
  const demo = provider === "demo";
  const warning = needsReviewServer() ? scopeUpgradeNote : demo ? "" :
      !session.math_writing.available ? session.math_writing.reason :
      !session.providers.available ? session.providers.reason : "";
  toggle("scope-upgrade", !!warning);
  label("scope-upgrade", warning);
  const context = whole ? "全文正文" :
      (selectedFile ? "当前文件正文" : "所选段落") + "、对应陈述、同一证明及相关上文与引用";
  const scopeNote = selectedFile && root && root.id !== rr[0].file_id ?
      "仅润色 " + rr[0].path + "，上下文来自 " + root.path + "。" : "";
  const details = !rr.length || selecting ? "" : demo ? "离线示例只使用预先写好的改文，不调用模型。" :
      scopeNote + "点击后将" + context + "、写作要求和 math-writing 交给 " + providerNames[provider] +
      " 润色。有改动时独立复核，必要时自动返修。原稿暂不改动。";
  label("read-scope", details);
  toggle("read-scope", !!details);
  label("edit-scope", rr.length ? "选区 · " + rr.map(r => r.path + ":" + (r.line || "选区")).join("、") : "");
  label("narrow-note", readonlyMode() ? "仅生成对照，禁止写回原稿。" :
        instructionParts().length ? (rr.length ? "仅提交指定的分项。" : "请确认所选段落的序号。") :
        groupedRanges().length !== rr.length ? "已排除受保护的陈述。" : "");
  const shown = visibleTask();
  const working = pending(shown);
  label("start", working ? "查看进度" : submitting ? "提交中…" : demo ? "查看对照" : "一键润色");
  button("start").disabled = submitting || selecting || switchingFile || !ws?.main_id ||
      (!working && (!rr.length || !!warning));
  button("comparison-tab").disabled = !shown;
  if (view === "draft" && !shown) setView("reader");
  if (view === "diff") renderDiff();
}
async function chooseClaim(id, current) {
  const c = outline.claims.find(c => c.id === id || c.label === id);
  if (!c)
    return;
  const proofDefault = c.kind !== "remark" && c.proofs.length > 0;
  const dest = proofDefault ? c.proofs[0] : c.statement[0];
  if (dest) {
    const reading = claimReading(c);
    if (c.kind === "remark") reading.ranges = c.statement;
    await openFile(dest.file_id, dest, reading);
    if (!current() || file?.id !== dest.file_id || dirty())
      return;
  }
  selectClaim(c, proofDefault);
}
function selectClaim(c, proofDefault) {
  claim = c;
  labelTarget = claimTitle(c);
  select("part").value = proofDefault ? "proof" : "statement";
  selectPart(false);
  renderNav();
}
function selectPart(jump) {
  if (!claim)
    return;
  const p = select("part").value;
  activeRanges = [...(
      p === "proof"         ? claim.proofs :
          p === "statement" ? claim.statement :
                              claim.statement.concat(claim.proofs))];
  frozenOutlineRevision = outline.revision;
  renderScope();
  if (jump && activeRanges.length) {
    const reading = claimReading(claim);
    if (claim.kind === "remark") reading.ranges = activeRanges;
    return openFile(activeRanges[0].file_id, activeRanges[0], reading);
  }
}
function readParagraphSelection() {
  if (view !== "reader") return;
  const selection = window.getSelection();
  const pane = el("reader-pane");
  selectedParagraphs = [];
  if (selection?.rangeCount && !selection.isCollapsed && selection.toString().trim() &&
      pane.contains(selection.anchorNode) && pane.contains(selection.focusNode)) {
    const range = selection.getRangeAt(0);
    const elements = Array.from(pane.querySelectorAll("p[data-tex-start][data-tex-end]"));
    const spans = elements.filter(p => range.intersectsNode(p)).map(p => ({
      start: Number(p.getAttribute("data-tex-start")), end: Number(p.getAttribute("data-tex-end"))
    }));
    selectedParagraphs = paragraphSourceRanges(readerLocations, spans);
    el("selection-bar").querySelector("span").textContent = "按整段选择 · " + spans.length + " 段";
  }
  toggle("selection-bar", selectedParagraphs.length > 0 && !dirty() && !external);
}
el("reader-pane").addEventListener("pointerup", readParagraphSelection);
el("reader-pane").addEventListener("keyup", readParagraphSelection);

function selectText(append = false) {
  if (view === "reader") {
    if (!selectedParagraphs.length || dirty() || external)
      throw new Error("请在当前正文中选中要审阅的段落。");
    changeSelection();
    if (append) keptRanges = groupedRanges();
    claim = null;
    activeRanges = [...selectedParagraphs];
    labelTarget = "正文段落";
    frozenOutlineRevision = outline.revision;
    renderScope();
    return;
  }
  if (!file || editor.selectionStart === editor.selectionEnd)
    throw new Error("请先在源码中选中一段文字。");
  if (dirty() || external)
    throw new Error("请先保存或合并当前文件，然后重新选择。");
  changeSelection();
  const start = byteOffset(raw, editor.selectionStart), end = byteOffset(raw, editor.selectionEnd);
  const r = {
    file_id: file.id,
    path: file.path,
    start,
    end,
    line: editor.value.slice(0, editor.selectionStart).split("\n").length,
    revision
  };
  if (append)
    keptRanges = groupedRanges();
  claim = null;
  activeRanges = [r];
  labelTarget = file.path + " · 手动选区";
  frozenOutlineRevision = outline.revision;
  renderScope();
}
function selectCurrentFile() {
  if (!file || file.kind !== "tex") return;
  if (dirty() || external) throw new Error("请先保存或合并当前文件。");
  // A file span uses the original byte offsets. It never expands inputs, even
  // if a theorem or its proof continues in another file.
  const span = outline.whole.find(r => r.file_id === file.id);
  if (span && span.revision !== revision) throw new Error("文件已更新，请刷新后重选。");
  wholeSelected = false;
  claim = null;
  keptRanges = [];
  activeRanges = span ? [span] : [];
  labelTarget = (span ? "当前文件 · " : "没有可选正文 · ") + file.path;
  frozenOutlineRevision = outline.revision;
  readingSelection = span && file.id === ws.main_id && outline.whole.length > 1 ?
      {title:file.path, ranges:[span]} : null;
  selectedParagraphs = [];
  toggle("selection-bar", false);
  el("scope-options").removeAttribute("open");
  if (view === "pdf" || view === "diff") setView("reader");
  else if (view === "reader") renderReader();
  renderNav();
  renderScope();
}
async function chooseFull(current) {
  if (!outline)
    return;
  const rev = outline.revision;
  const ranges = outline.whole;
  await openFile(ws.main_id, null, null, "reader");
  if (!current() || file?.id !== ws.main_id || dirty() || rev !== outline.revision) return;
  wholeSelected = true;
  claim = null;
  keptRanges = [];
  activeRanges = ranges.filter(r => r.end > r.start);
  labelTarget = outline.whole.length > 1 ? "全文 · 含引入文件" : "全文";
  frozenOutlineRevision = rev;
  renderScope();
}
async function chooseSection(i, current) {
  const s = outline.sections[i];
  if (!s)
    return;
  await openFile(s.file_id, s, {title: s.title, ranges: s.ranges || [s], section:true});
  if (!current() || file?.id !== s.file_id)
    return;
  claim = null;
  activeRanges = s.ranges || [s];
  labelTarget = s.title || "章节";
  frozenOutlineRevision = outline.revision;
  renderScope();
}
function selectStandaloneProof(ranges) {
  claim = null;
  activeRanges = ranges;
  labelTarget = ranges[0].title || "证明";
  frozenOutlineRevision = outline.revision;
  renderScope();
}
async function bindProof(i, current) {
  const range = outline.unassigned_proofs[i];
  await openFile(range.file_id, range);
  if (!current() || file?.id !== range.file_id)
    return;
  const parts = outline.unassigned_proofs.filter(p => (p.proof_id || p.id) === (range.proof_id || range.id));
  if (!outline.claims.length) return selectStandaloneProof(parts);
  const v = await modal(
      "未归属的证明",
      `<p>${h(range.path)}:${
          h(range.line)}</p><label for="bind-claim">手动绑定到</label><select id="bind-claim">${
          outline.claims
              .map(c => `<option value="${h(c.id)}">${h(c.title || c.label || c.kind)}</option>`)
              .join("")}</select>`,
      [["仅选择证明", "select"], ["保存绑定", "bind"]]);
  if (!current()) return;
  if (v === "bind") {
    await api(scoped("bindings"), "POST", {
      revision: outline.revision,
      claim_id: select("bind-claim").value,
      proof_range_id: range.id
    });
    await refreshOutline();
  } else if (v === "select") selectStandaloneProof(parts);
}
async function startTask() {
  if (submitting || selecting || switchingFile || pending(visibleTask()))
    return;
  if (dirty() || external)
    throw new Error("请先保存或合并当前编辑，再润色。");
  const ranges = chosenRanges();
  if (!ws?.main_id || !outline || !ranges.length)
    throw new Error("请选择 TeX 文件及润色范围。");
  if (outline.revision !== frozenOutlineRevision)
    throw new Error("目标版本已改变，请重新选择。");
  const provider = select("provider").value;
  const epoch = appEpoch, version = selectionVersion, reviewScope = includesWholePaper(ranges) ? "whole" : "selected";
  if (needsReviewServer()) throw new Error(scopeUpgradeNote);
  // The provider and scope are displayed beside the explicit action.
  const consent = provider !== "demo";
  el("scope-options").removeAttribute("open");
  submitting = true;
  renderScope();
  try {
    const t = await api(scoped("tasks"), "POST", {
      main_id: ws.main_id,
      revision: outline.revision,
      mode: reviewMode,
      provider,
      consent,
      review_scope: reviewScope,
      web_search: false,
      edit_scope: readonlyMode() ? "none" : "selected_ranges",
      instructions: area("instructions").value,
      targets: ranges.map(
          r => r.id ? {range_id: r.id} :
                      {file_id: r.file_id, start: r.start, end: r.end, revision: r.revision})
    });
    if (epoch !== appEpoch)
      return;
    if (version === selectionVersion) {
      openedTaskId = t.id;
      assignTask(t);
      keptRanges = [];
    }
    await refreshHistory(epoch);
  } finally {
    submitting = false;
    renderScope();
  }
}
let writingDraft = false;
let taskLoadNo = 0;
let highlight = true;
watchComparisons(el("draft-pane"));

function assignTask(t, fromHistory = false) {
  const switched = task?.id !== t.id;
  if (!switched && t.version < task.version) return;
  task = t;
  if (fromHistory) openedTaskId = t.id;
  seenTaskVersion = t.version + ":" + t.status + ":" + t.events?.length + ":" + String(t.stale) +
      ":" + t.patches?.map(p => p.status).join();
  const shown = visibleTask();
  if (shown) sessionStorage.setItem("polya:task:" + ws.id + ":" + t.main_id, t.id);
  button("comparison-tab").disabled = !shown;
  renderNav();
  if (shown && (switched || fromHistory)) {
    input("mobile-reader").checked = true;
    setView("draft");
    el("draft-pane").scrollTop = 0;
  } else if (view === "draft") renderDraft();
  else if (view === "diff") renderDiff();
}

async function loadTask(id, fromHistory = false) {
  const epoch = appEpoch, request = ++taskLoadNo, previousId = task?.id;
  const t = await api(scoped("tasks/" + id));
  if (epoch === appEpoch && request === taskLoadNo && task?.id === previousId) assignTask(t, fromHistory);
}

function draftTargetTitle(target, t = task) {
  const frozenClaim = t.reading_claims?.find(c => c.target_ids.includes(target.id));
  if (frozenClaim) return frozenClaim.title + " · 证明";
  const owner = t.main_id === ws?.main_id && outline?.claims.find(c =>
    [...c.statement, ...c.proofs].some(r => r.id === target.range_id));
  if (!owner) {
    const env = /^\s*\\begin\s*\{(remark|rem|rmk)\}/.exec(target.text || "");
    if (env) return "Remark" + (target.title && !target.title.includes("（无标签）") ? " · " + target.title : "");
    return target.title || basename(target.path);
  }
  const title = claimTitle(owner);
  return owner.proofs.some(r => r.id === target.range_id) ? title + " · 证明" : title;
}
function taskScopeTitle(t) {
  if (t.review_scope === "whole") return "全文润色";
  const r = t.targets[0];
  if (!r) return "历史任务";
  const name = draftTargetTitle(r, t);
  return name + (t.targets.length > 1 ? " 等 " + t.targets.length + " 段" : "");
}

function readyIds() {
  return (visibleTask()?.patches || []).filter(p => p.status === "ready" && isSelectable(p, task.patches))
      .map(p => p.id);
}

function comparedPatches(t) {
  return t.patches.filter(p => p.before !== p.after && (p.status === "accepted" ||
      (p.status === "ready" && isSelectable(p, t.patches))));
}

async function copyPolished() {
  const t = visibleTask();
  if (!t || t.status !== "completed") return;
  const text = comparedPatches(t).map(p => p.after).join("\n\n");
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    message("已复制润色后的 TeX。");
  } catch {
    await modal("润色后的 TeX", '<textarea readonly rows="12" id="copy-source">' + h(text) + '</textarea>');
  }
}

function renderDraft() {
  const t = visibleTask();
  if (!t) {
    html("draft-pane", '<p class="empty">选择证明后即可润色，也可以从历史打开已有对照。</p>');
    return;
  }
  const title = h(taskScopeTitle(t));
  const sameMain = t.main_id === ws.main_id;
  const unchanged = t.status === "completed" && !comparedPatches(t).length;
  if (t.status !== "completed" || unchanged) {
    const active = pending(t);
    const retry = sameMain && !t.stale && t.mode === reviewMode && !active && !unchanged;
    const status = active ? "正在润色…" : unchanged ? (t.provider === "demo" ?
        "这段原文没有对应的离线改稿。" : "本次未改动原文。") :
        t.status === "cancelled" ? "已取消润色，原稿未改动。" :
        t.mode === reviewMode ? t.summary : "这次任务没有可用的润色稿。";
    const action = active ? '<button data-action="cancel-task">取消</button>' :
        retry ? '<button data-action="retry">重新润色 · ' + h(providerNames[t.provider]) + '</button>' :
        '<button data-view="reader">返回原稿</button>';
    html("draft-pane", '<div class="draft-state"><strong>' + title + '</strong><p role="status">' +
        h(status) + '</p>' + action + '</div>');
    return;
  }
  const patches = comparedPatches(t);
  const unsaved = dirty() || external;
  const undone = revertedPatches(t, changes);
  const hasReady = readyIds().length > 0;
  const historical = t.mode === reviewMode && t.provider !== "demo" && !t.polish_review && hasReady;
  const canWrite = sameMain && t.edit_scope !== "none" && !historical && !t.stale && !unsaved && !writingDraft;
  const actions = historical ? '<span class="small">旧版对照 · 仅预览</span>' :
      t.edit_scope === "none" ? '<span class="small">仅预览</span>' :
      hasReady ? '<button class="primary" data-action="apply-picked" ' +
      (canWrite ? "" : "disabled") + '>写回润色稿</button>' :
      '<span class="small">' + (undone.size ? "已撤销写回" : "已写回") + '</span>';
  const warning = !sameMain ? "请切回原主文件后再写回。" :
      t.stale && hasReady ? "原稿已更新。这里保留原来的对照，请重新选择当前版本润色。" :
      unsaved ? "请先保存或合并编辑器中的改动。" : "";
  const options = readerOptions(t);
  const bodies = patches.map(p => {
    const target = t.targets.find(r => r.id === p.target_id);
    const caption = patches.length > 1 && target ?
        '<h3 class="draft-target-title">' + h(draftTargetTitle(target, t) + " · " + targetLocation(target, p.before)) + '</h3>' : "";
    return '<section class="draft-passage">' + caption + comparisonHTML(p.before, p.after, options, highlight) + '</section>';
  }).join("");
  html("draft-pane", `<div class="draft-toolbar">
    <strong class="draft-title">${title}${t.provider === "demo" ? ' <small>离线示例</small>' : ""}</strong>
    <div class="draft-actions">
      <button aria-pressed="${highlight}" data-action="toggle-highlight">${highlight ? "隐藏高亮" : "显示高亮"}</button>
      <button data-action="copy-tex">复制 TeX</button>${actions}
    </div>
    </div>${warning ? '<p class="warning">' + h(warning) + '</p>' : ""}${bodies}`);
}
async function applyIds(ids) {
  if (dirty() || external)
    throw new Error("请先保存或合并当前编辑，再写回润色稿。");
  if (!ids.length) throw new Error("当前没有可写回的改动。");
  if (writingDraft || !visibleTask() || task.edit_scope === "none" || task.stale ||
      task.main_id !== ws.main_id || task.status !== "completed") {
    throw new Error("请打开当前稿件已完成的对照，再写回润色稿。");
  }
  const beforeTask = task, epoch = appEpoch;
  const choices = beforeTask.patches.filter(p => ids.includes(p.id));
  if (choices.length !== ids.length || choices.some(p => p.status !== "ready" || !isSelectable(p, beforeTask.patches)))
    throw new Error("润色稿已更新，请重新预览。");
  const {errors} = composeDraft(beforeTask, new Set(ids), changes);
  if (errors.length) throw new Error(errors.join(" "));
  const destinations = [...new Set(beforeTask.targets.filter(r => choices.some(p => p.target_id === r.id))
                                      .map(r => r.path))];
  const approved = await modal("写回润色稿？",
      `<p>确认后将更新 ${destinations.map(path => "<b>" + h(path) + "</b>").join("、")} 中的 ${ids.length} 项修改。</p>`,
      [["继续比较", "cancel"], ["确认写回", "write"]]);
  if (approved !== "write" || appEpoch !== epoch || visibleTask()?.id !== beforeTask.id || writingDraft) return;
  writingDraft = true;
  renderDraft();
  try {
    const applied = await api(scoped("tasks/" + beforeTask.id + "/apply"), "POST", {
      patch_ids: ids,
      version: beforeTask.version,
      revision: beforeTask.revision
    });
    if (epoch === appEpoch && task?.id === beforeTask.id) assignTask(applied.task);
  } catch (e) {
    if (e.status === 409) {
      if (epoch !== appEpoch) return;
      const selected = beforeTask.patches.filter(p => ids.includes(p.id));
      const targets = beforeTask.targets.filter(t => selected.some(p => p.target_id === t.id));
      const entries = await Promise.all([...new Set(targets.map(t => t.file_id))].map(async id => {
        const source = await api(scoped("files/" + id));
        return `<details><summary>当前磁盘版本 · ${h(source.path)}</summary><textarea rows="6" readonly>${h(source.text)}</textarea></details>`;
      }));
      if (epoch !== appEpoch) return;
      const choice = await modal("写回冲突", `<p>${h(e.message)}</p><details><summary>查看 TeX 差异</summary>${selected.map(diff).join("")}</details>${entries.join("")}
        <p>原文件和润色稿都已保留，可重新选择原文。</p>`,
        [["保留对照","keep"],["重新选择原文","read"]]);
      if (choice === "read") {
        if (targets[0]) await openFile(targets[0].file_id);
        await syncSource();
        await refreshOutline();
      }
      return;
    }
    throw e;
  } finally {
    writingDraft = false;
    if (appEpoch === epoch && view === "draft") renderDraft();
  }
  if (epoch !== appEpoch || task?.id !== beforeTask.id)
    return;
  await syncSource();
  await refreshOutline();
  await refreshHistory();
  if (task?.id === beforeTask.id) await loadTask(beforeTask.id);
  await refreshBuild();
  message("已写回润色稿，可在历史中撤销。");
  if (prefs.auto_compile && trackedSource()?.main_candidate)
    await compilePDF();
}
async function undoChange(id) {
  if (dirty() || external)
    throw new Error("请先保存或合并当前编辑，再撤销写回。");
  await api(scoped("changes/" + id + "/undo"), "POST", {});
  await syncSource();
  await refreshOutline();
  await refreshHistory();
  if (task)
    await loadTask(task.id);
  await refreshBuild();
  message("已撤销此修改。");
}
async function refreshBuild(epoch = appEpoch) {
  const b = await api(scoped("builds"));
  if (epoch !== appEpoch)
    return;
  build = b || {};
  showBuild();
}
function showBuild() {
  const compilable = trackedSource()?.main_candidate;
  const desc = {
    idle: "尚未编译",
    none: "尚未编译",
    success: "编译完成",
    completed: "编译完成",
    failed: "编译失败",
    running: "编译中",
    unavailable: "缺少 TeX 引擎"
  };
  label(
      "build-status",
      !compilable ? "独立 TeX 文件 · 无需编译" : building ? "编译中…" :
                 (desc[build.status] || build.status || "尚未编译") +
              (build.stale ? " · PDF 已过期" : ""));
  toggle("build-details", !!(build.errors?.length || build.log));
  button("compile").disabled = building || !compilable || !session?.engines?.length;
  button("compile").title = compilable ? "编译 " + trackedSource().path : "编译 PDF 需要含 documentclass 的主文件";
  if (view === "pdf" || view === "split") renderPDF();
  if (view === "reader") renderReader();
}
async function compilePDF() {
  if (building)
    return;
  if (!trackedSource()?.main_candidate || !session.engines.length)
    throw new Error("请选择主文件并安装 TeX 引擎。");
  if (dirty() || external)
    throw new Error("请先保存或合并当前编辑再编译。");
  const epoch = appEpoch;
  if (await modal(
          "编译本地稿件",
          `<p>仅编译你信任的论文项目。本次使用 ${h(select("engine").value)} 编译 ${
              h(files.find(x => x.id === ws.main_id)?.path)}。</p>`,
          [["取消", "cancel"], ["信任并编译", "build"]]) !== "build")
    return;
  building = true;
  showBuild();
  try {
    const b = await api(scoped("builds"), "POST", {engine: select("engine").value, trusted: true});
    if (epoch !== appEpoch)
      return;
    build = b;
    activePdf = "";
    shownPDF = "";
    await refreshBuild(epoch);
    if (build.pdf_url) {
      setView("pdf");
      await refreshOutline(epoch);
    }
    if (build.status === "failed")
      await logDialog();
  } finally {
    building = false;
    showBuild();
  }
}
async function logDialog() {
  const errors = build.errors || [];
  const val = await modal(
      "编译记录",
      `<p>${h(build.status)}</p>${
          errors
              .map(
                  (e, i) => `<p class="error">${
                      e.path ? `<button data-log="${i}" type="button">${h(e.path)}:${
                                   h(e.line)}</button> ` :
                               ""}${h(e.message || e)}</p>`)
              .join("")}${build.log ? `<pre class="detail">${h(build.log)}</pre>` : ""}`);
  if (val.startsWith("loc:")) {
    const e = errors[Number(val.slice(4))],
          f = files.find(f => f.path === e.path);
    if (f) {
      await openFile(f.id);
      if (file?.id === f.id) {
        setView("source");
        const pos = editor.value.split("\n").slice(0, Math.max(0, e.line - 1)).join("\n").length;
        editor.focus();
        editor.setSelectionRange(pos, pos);
        editor.scrollTop =
            Math.max(0, (e.line - 3) * parseFloat(getComputedStyle(editor).lineHeight));
      }
    }
  }
}
async function optionsDialog() {
  const epoch = appEpoch;
  const cfg = await api(scoped("preferences"));
  if (epoch !== appEpoch) return;
  const v = await modal(
      "写作偏好",
      `<label for="pref-paper">本篇约定</label><textarea id="pref-paper" rows="5">${
          h(cfg.paper)}</textarea><label for="pref-global">长期偏好</label><textarea id="pref-global" rows="5">${
          h(cfg.global)}</textarea><label class="check"><input id="auto" type="checkbox" ${
          cfg.auto_compile ? "checked" : ""} ${trackedSource()?.main_candidate ? "" : "disabled"}> 写回后打开编译确认</label>`,
      [["取消", "cancel"], ["保存偏好", "save"]]);
  if (v === "save") {
    prefs = await api(scoped("preferences"), "PUT", {
      paper: area("pref-paper").value,
      global: area("pref-global").value,
      auto_compile: input("auto").checked
    });
    message("已保存偏好");
  }
}
function showLibrary(on) {
  toggle("library", on);
  toggle("show-left", !on);
  toggle("left-grip", on);
  el("desk").classList.toggle("without-library", !on);
}
function resizeLibrary() {
  const grip = el("left-grip");
  const resize = n => {
    const width = Math.max(170, Math.min(n, innerWidth * .4)) + "px";
    localStorage.setItem("polya:width:left", width);
    el("desk").style.setProperty("--left", width);
  };
  const saved = localStorage.getItem("polya:width:left");
  if (saved) el("desk").style.setProperty("--left", saved);
  grip.onpointerdown = e => grip.setPointerCapture(e.pointerId);
  grip.onpointermove = e => { if (grip.hasPointerCapture(e.pointerId)) resize(e.clientX); };
  grip.onpointerup = e => { if (grip.hasPointerCapture(e.pointerId)) grip.releasePointerCapture(e.pointerId); };
  grip.onkeydown = e => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      resize(el("library").getBoundingClientRect().width + (e.key === "ArrowRight" ? 12 : -12));
    }
  };
}
function updateScreen() {
  setView(view);
  renderNav();
  renderScope();
  showBuild();
  updateStatus();
}
async function chooseFile(id) {
  const entry = files.find(f => f.id === id);
  if (!entry || switchingFile) return;
  const epoch = appEpoch;
  // The user can cancel the unsaved-edit dialog without losing a selection.
  if (file?.id !== id && dirty() && !await leaveFile()) return;
  if (epoch !== appEpoch) return;
  // Changing the index also changes the claim IDs, preferences and revision.
  // Never send a range from one index to a task in the next.
  if (entry.kind === "tex" && (id !== ws.focus_id || !outline?.files.includes(id))) {
    switchingFile = true;
    select("main").disabled = true;
    renderScope();
    try {
      const w = await api("/api/workspaces/" + ws.id, "PATCH", {file_id:id});
      if (epoch !== appEpoch) return;
      if (w.main_id !== ws.main_id) {
        await enter(w, true);
        return;
      }
      ws = w;
    } finally {
      switchingFile = false;
      select("main").disabled = false;
      if (ws && outline) renderScope();
    }
  }
  return navigateSelection(async current => {
    await openFile(id, null, null, null, true);
    if (!current() || (id !== file?.id && id !== selectedResource)) return;
    if (entry.kind === "tex" && !keptRanges.length && !dirty() && !external) {
      selectCurrentFile();
      return;
    }
    labelTarget = keptRanges.length ? "已追加的润色目标" : "";
    renderNav();
  });
}
async function onAction(action, id) {
  if (action === "folder") {
    if (!expandedFolders.delete(id)) expandedFolders.add(id);
    renderNav();
    const folder = el("navlist").querySelector(`[data-action="folder"][data-id="${CSS.escape(id)}"]`);
    if (folder instanceof HTMLElement) folder.focus({preventScroll: true});
    return;
  }
  if(action==="jump-claim"){
    const c=outline.claims.find(c=>c.id===id);
    if(c?.statement[0])await openFile(c.statement[0].file_id,c.statement[0]);
    return;
  }
  if (action === "file") return chooseFile(id);
  if (action === "claim")
    return navigateSelection(current => chooseClaim(id, current));
  if (action === "equation") return navigateSelection(async current => {
    const r = outline.equations[Number(id)];
    await openFile(r.file_id, r);
    if (current() && file?.id === r.file_id && !dirty()) {
      claim = null;
      activeRanges = [r];
      labelTarget = r.label;
      frozenOutlineRevision = outline.revision;
    }
  });
  if (action === "section")
    return navigateSelection(current => chooseSection(Number(id), current));
  if (action === "unassigned")
    return navigateSelection(current => bindProof(Number(id), current));
  if (action === "bib") {
    const b = outline.bibliography[+id];
    if (b.file_id)
      return openFile(b.file_id, b.start != null ? b : null);
    return;
  }
  if (action === "task") {
    changeSelection(false);
    const version = selectionVersion;
    selecting = true;
    renderScope();
    try {
      const epoch = appEpoch;
      const t = await api(scoped("tasks/" + id));
      if (epoch !== appEpoch || version !== selectionVersion) return;
      selecting = false;
      assignTask(t, true);
    } finally {
      if (version === selectionVersion) { selecting = false; renderScope(); }
    }
    return;
  }
  if (action === "clear-kept") {
    changeSelection();
    keptRanges = [];
    renderScope();
    return;
  }
  if (action === "jump-target") {
    const r = task.targets.find(r => r.id === id);
    if (r) {
      if (task.stale) {
        await openFile(r.file_id);
        message("任务依据已过期，已定位到当前文件。");
      } else
        await openFile(r.file_id, r);
    }
    return;
  }
  if (action === "toggle-highlight") {
    highlight = !highlight;
    renderDraft();
    const button = el("draft-pane").querySelector("button[data-action=toggle-highlight]");
    if (button instanceof HTMLElement) button.focus({preventScroll:true});
    return;
  }
  if (action === "apply-picked") return applyIds(readyIds());
  if (action === "undo-change") return undoChange(id);
  if (action === "copy-tex") return copyPolished();
  if (action === "cancel-task") {
    if (!visibleTask()) return;
    const previous = task.id, version = selectionVersion;
    const t = await api(scoped("tasks/" + task.id + "/cancel"), "POST", {});
    if (previous !== task?.id || version !== selectionVersion) return;
    if (t.id)
      assignTask(t);
    else
      await loadTask(task.id);
    await refreshHistory();
    renderScope();
    return;
  }
  if (action === "retry") {
    if (!visibleTask() || pending(task) || submitting || task.stale || task.main_id !== ws.main_id) return;
    const previous = task.id, version = selectionVersion;
    submitting = true;
    try {
      const t = await api(scoped("tasks/" + task.id + "/retry"), "POST",
                          {mode:reviewMode, web_search:false, consent:task.provider !== "demo"});
      if (previous !== task?.id || version !== selectionVersion) return;
      assignTask(t, true);
      await refreshHistory();
    } finally {
      submitting = false;
      renderScope();
    }
  }
}
document.addEventListener("click", e => {
  const b = /** @type {Element} */ (e.target)?.closest("button");
  if (!b)
    return;
  const a = b.dataset;
  if (a.formulaSource !== undefined) {
    const source = b.nextElementSibling;
    if (source instanceof HTMLElement && source.matches("code.math-fallback")) {
      source.hidden = !source.hidden;
      b.setAttribute("aria-expanded", String(!source.hidden));
      b.textContent = source.hidden ? "查看原式" : "收起原式";
    }
    return;
  }
  if (a.log !== undefined) {
    dialog.close("loc:" + a.log);
    return;
  }
  if (a.action) {
    run(() => onAction(a.action, a.id));
    return;
  }
  if (a.nav) {
    nav = a.nav;
    renderNav();
    if (nav === "history")
      run(refreshHistory);
    return;
  }
  if (a.view) {
    setView(a.view);
    return;
  }
  if (a.recent) {
    const w = recent.find(w => w.id === a.recent);
    if (w)
      run(() => openWorkspace(w.path));
    return;
  }
  if (a.forget) {
    run(async () => {
      await api("/api/workspaces/" + a.forget, "DELETE");
      recent = await api("/api/workspaces");
      renderRecent();
    });
    return;
  }
  if (a.selection) {
    run(() => selectText());
  }
});
document.addEventListener("change", e => {
  const box = /** @type {HTMLInputElement} */ (e.target);
  if (box.dataset.piece) {
    const r = claim?.statement.concat(claim.proofs).find(r => r.id === box.dataset.piece);
    if (!r)
      return;
    changeSelection();
    activeRanges = activeRanges.filter(a => a.id !== r.id);
    if (box.checked)
      activeRanges.push(r);
    renderScope();
    if (box.checked)
      run(() => openFile(r.file_id, r));
  }
});
el("open-form").onsubmit = e => {
  e.preventDefault();
  run(() => openWorkspace(input("path").value.trim()));
};
button("example").onclick = () => run(async () => {
  await openWorkspace(session.dini_example);
  if (!ws || ws.path !== session.dini_example || select("provider").value !== "demo") return;
  const saved = history.find(t => t.main_id === ws.main_id && t.mode === "polish" && t.provider === "demo" &&
      t.status === "completed" && t.patches.length && t.targets.some(r => r.text.includes("\\begin{proof}")));
  if (saved && (saved.revision === outline.revision || saved.changes.length)) {
    await loadTask(saved.id, true);
    return;
  }
  const dini = outline.claims.find(c => c.label === "thm:dini");
  if (!dini?.proofs.length) return;
  if (claim !== dini) await navigateSelection(current => chooseClaim(dini.id, current));
  if (claim === dini && ws?.path === session.dini_example && select("provider").value === "demo")
    await startTask();
});
button("multi-example").onclick = () => run(() => openWorkspace(session.example));
button("pick-folder").onclick = () => run(() => openWorkspace());
button("pick-file").onclick = () => run(() => openWorkspace(undefined, "file"));
button("home").onclick = () => run(showWelcome);
select("main").onchange = () => run(async () => {
  const id = select("main").value;
  updateFilePicker();
  if (id) await chooseFile(id);
});
button("start").onclick = () => run(() => pending(visibleTask()) ? setView("draft") : startTask());
select("provider").onchange = renderScope;
area("instructions").oninput = () => {
  if (!selecting) changeSelection(false);
  renderScope();
};
select("part").onchange = () => run(() => { changeSelection(); return selectPart(true); });
button("keep-target").onclick = () => {
  keptRanges = groupedRanges();
  message("已追加到润色范围，可继续选择其他目标。");
  renderScope();
};
button("whole").onclick = () => run(() => navigateSelection(chooseFull));
button("current-file").onclick = () => run(() => { changeSelection(); selectCurrentFile(); });
button("add-range").onclick = () => run(() => selectText(true));
button("compile").onclick = () => run(compilePDF);
button("build-details").onclick = () => run(logDialog);
button("options").onclick = () => run(optionsDialog);
button("save").onclick = () => run(saveFile);
button("find").onclick = () => {
  toggle("searchbar", true);
  input("query").focus();
};
button("end-search").onclick = () => toggle("searchbar", false);
el("searchbar").onsubmit = e => {
  e.preventDefault();
  const q = input("query").value;
  if (!q)
    return;
  const p = editor.value.indexOf(q, editor.selectionEnd), i = p >= 0 ? p : editor.value.indexOf(q);
  if (i < 0) {
    message("未找到匹配文本");
    return;
  }
  editor.focus();
  editor.setSelectionRange(i, i + q.length);
  editor.scrollTop = Math.max(
      0,
      (editor.value.slice(0, i).split("\n").length - 3) *
          parseFloat(getComputedStyle(editor).lineHeight));
};
editor.oninput = () => {
  raw = updateRaw(raw, editor.value);
  updateGutter();
  updateStatus();
};
editor.onscroll = () => {
  el("gutter").scrollTop = editor.scrollTop;
};
const checkSelection = () => {
  if (deferSelection)
    return;
  toggle(
      "selection-bar",
      !!file && editor.selectionStart !== editor.selectionEnd && (view === "source" || view === "split"));
  updateStatus();
};
editor.onkeyup = checkSelection;
editor.onmouseup = checkSelection;
editor.onselect = checkSelection;
window.addEventListener("beforeunload", e => {
  if (dirty()) {
    e.preventDefault();
    e.returnValue = "";
  }
});
document.addEventListener("keydown", e => {
  if (!ws || dialog.open || !(e.metaKey || e.ctrlKey))
    return;
  if (e.key.toLowerCase() === "s") {
    e.preventDefault();
    run(saveFile);
  }
  if (e.key.toLowerCase() === "f" && (view === "source" || view === "split")) {
    e.preventDefault();
    button("find").click();
  }
});
button("show-left").onclick = () => showLibrary(true);
button("collapse-left").onclick = () => showLibrary(false);
resizeLibrary();
document.addEventListener("pointerdown", e => {
  if (!el("scope-options").contains(/** @type {Node} */ (e.target))) el("scope-options").removeAttribute("open");
});
document.addEventListener("keydown", e => {
  if (e.key === "Escape") el("scope-options").removeAttribute("open");
});
async function tick() {
  if (!ws || !ws.main_id || polling || submitting || switchingFile || dialog.open)
    return;
  polling = true;
  const epoch = appEpoch;
  try {
    await syncSource();
    if (epoch !== appEpoch)
      return;
    if (task) {
      const id = task.id, t = await api(scoped("tasks/" + id));
      if (epoch !== appEpoch || task?.id !== id)
        return;
      const signature = t.version + ":" + t.status + ":" + t.events?.length + ":" +
          String(t.stale) + ":" + t.patches?.map(p => p.status).join();
      if (signature !== seenTaskVersion) {
        assignTask(t);
        renderScope();
        await refreshHistory(epoch);
      }
    }
    if (++pollCount % 3 === 0 && epoch === appEpoch) {
      const o = await api(scoped("outline"));
      if (epoch !== appEpoch)
        return;
      if (o.revision !== outline?.revision) {
        await refreshOutline(epoch);
        await refreshBuild(epoch);
      }
      const fs = await api(scoped("files"));
      if (epoch !== appEpoch)
        return;
      if (JSON.stringify(fs) !== JSON.stringify(files)) {
        files = fs;
        renderFilePicker();
        showBuild();
        renderNav();
      }
      if (build?.status === "running")
        await refreshBuild(epoch);
    }
  } catch (e) {
    if (epoch === appEpoch)
      message("同步中断 · " + e.message, true);
  } finally {
    polling = false;
  }
}
async function init() {
  session = /** @type {import("./contracts").Session} */ (await api("/api/session"));
  const p = session.providers;
  const realProvider = session.real_provider || "codex";
  const remoteOption = select("provider").options[1];
  remoteOption.value = realProvider;
  remoteOption.text = providerNames[realProvider];
  const ready = realProvider === "openai" ? "已配置" : "已登录";
  label("codex-status", providerNames[realProvider] + " " + (p.available ? ready : "不可用"));
  el("codex-status").title = p.reason || p.version || "";
  html(
      "engine",
      (session.engines || []).map(e => `<option>${h(e)}</option>`).join("") ||
          "<option>无 TeX 引擎</option>");
  recent = await api("/api/workspaces");
  renderRecent();
  const active = localStorage.getItem("polya:active"), w = recent.find(w => w.id === active);
  if (w)
    await enter(w);
  button("example").disabled = !session.dini_example;
  button("multi-example").disabled = !session.example;
  button("open").disabled = false;
  button("pick-folder").disabled = false;
  button("pick-file").disabled = false;
  setInterval(tick, 1200);
}
run(init);
