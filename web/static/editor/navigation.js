// Workspace outline, file picker, history and sidebar controls.
import { escaped as h, fileTreeRows, targetLocation } from "../shared/source.js";
import { api, scoped } from "./client.js";
import { button, editor, el, html, label, select, toggle } from "./dom.js";
import { basename, claimTitle, zh } from "./labels.js";
import { taskScopeTitle } from "./preview.js";
import { visibleTask } from "./ranges.js";
import { buffer, desk, dirty, expandedFolders, jobs, scope, trackedSource } from "./state.js";

export function renderRecent() {
  html(
    "recents",
    desk.recent.length
      ? desk.recent
          .map(
            w =>
              `<div class="recent-row"><button data-recent="${h(w.id)}"><b>${h(basename(w.path))}</b><small>${h(
                w.path
              )}</small></button><button data-forget="${h(w.id)}" aria-label="移除 ${h(
                basename(w.path)
              )} 的最近记录">移除</button></div>`
          )
          .join("")
      : '<p class="small">尚无最近打开的项目。</p>'
  );
}

export function updateFilePicker() {
  const current = buffer.file?.kind === "tex" ? buffer.file : trackedSource();
  select("main").value = current?.id || "";
  const root = trackedSource();
  select("main").title =
    (current?.path || "") + (root?.main_candidate && root.id !== current?.id ? " · 主文件 " + root.path : "");
  toggle("current-file", buffer.file?.kind === "tex");
}

export function updateFileButton() {
  button("current-file").disabled =
    scope.selecting ||
    buffer.switching ||
    jobs.submitting ||
    dirty() ||
    !!buffer.external ||
    !desk.outline?.whole.some(r => r.file_id === buffer.file?.id);
}

export function renderFilePicker() {
  const sources = desk.files.filter(f => f.kind === "tex");
  const group = (label, entries) =>
    entries.length
      ? '<optgroup label="' +
        label +
        '">' +
        entries.map(f => '<option value="' + h(f.id) + '">' + h(f.path) + "</option>").join("") +
        "</optgroup>"
      : "";
  html(
    "main",
    group(
      "主文件",
      sources.filter(f => f.main_candidate)
    ) +
      group(
        "其他 TeX 文件",
        sources.filter(f => !f.main_candidate)
      )
  );
  updateFilePicker();
}

function navRow(action, id, title, detail = "", active = false) {
  return `<button class="nav-button ${active ? "active" : ""}" data-action="${action}" data-id="${h(
    id
  )}"><strong>${h(title)}</strong>${detail ? `<small>${h(detail)}</small>` : ""}</button>`;
}

export function renderNav() {
  const tabs = el("navtabs").querySelectorAll("button");
  tabs.forEach(b => b.classList.toggle("active", b.dataset.nav === desk.nav));
  let contents = "";
  if (desk.nav === "files") {
    for (const row of fileTreeRows(desk.files, expandedFolders)) {
      const entry = row.file;
      const opened = expandedFolders.has(row.path);
      const active = entry && (entry.id === buffer.file?.id || entry.id === buffer.selectedResource);
      const action = entry ? 'data-action="file"' : `data-action="folder" aria-expanded="${opened}"`;
      const icon = entry ? "" : opened ? "▾" : "▸";
      contents += `<button class="nav-button file-tree-row${active ? " active" : ""}" ${action}
        data-id="${h(entry ? entry.id : row.path)}" title="${h(row.path)}" style="--depth:${row.depth}">
        <span aria-hidden="true">${icon}</span><strong>${h(row.name)}</strong>
        ${entry?.id === desk.workspace?.main_id ? (entry.main_candidate ? "<small>主文件</small>" : "<small>独立文件</small>") : ""}</button>`;
    }
  }
  if (desk.nav === "outline" && desk.outline) {
    if (desk.outline.sections.length)
      contents +=
        '<div class="nav-title">章节</div>' +
        desk.outline.sections.map((r, i) => navRow("section", i, r.title || r.path)).join("");
    if (desk.outline.claims.length)
      contents +=
        '<div class="nav-title">定理与环境</div>' +
        desk.outline.claims
          .map(c =>
            navRow(
              "claim",
              c.id,
              claimTitle(c),
              c.label && c.title !== c.label ? c.label : c.statement[0]?.path || "",
              scope.claim?.id === c.id
            )
          )
          .join("");
    if (desk.outline.equations.length)
      contents += `<details><summary>公式标签 · ${desk.outline.equations.length}</summary>${desk.outline.equations.map((r, i) => navRow("equation", i, r.label, r.path + ":" + r.line)).join("")}</details>`;
    if (desk.outline.unassigned_proofs?.length)
      contents +=
        '<div class="nav-title">' +
        (desk.outline.claims.length ? "未归属证明" : "证明") +
        "</div>" +
        desk.outline.unassigned_proofs
          .map((r, i) => navRow("unassigned", i, r.title || "证明", r.path + ":" + r.line))
          .join("");
    if (desk.outline.warnings.length)
      contents += `<details><summary>索引提示 · ${
        desk.outline.warnings.length
      }</summary><ul class="target-list">${desk.outline.warnings.map(w => `<li>${h(w)}</li>`).join("")}</ul></details>`;
  }
  if (desk.nav === "bib")
    contents =
      desk.outline?.bibliography.map((b, i) => navRow("bib", i, b.key || b.title || "文献", b.path)).join("") || "";
  if (desk.nav === "history") {
    const shown = visibleTask();
    contents =
      '<div class="nav-title">润色记录</div>' +
      jobs.history
        .map(t =>
          navRow(
            "task",
            t.id,
            taskScopeTitle(t),
            (t.provider === "demo" ? "离线示例 · " : "") +
              zh(t.status) +
              (t.targets[0] ? " · " + targetLocation(t.targets[0]) : ""),
            shown?.id === t.id
          )
        )
        .join("");
    if (jobs.changes.length)
      contents +=
        '<div class="nav-title">写回记录</div>' +
        jobs.changes
          .map(
            c =>
              `<div class="result-card"><b>${h(c.id.slice(0, 10))}</b><p class="compact">${h(
                c.time ? new Date(c.time / 1e6).toLocaleString() : c.status || "已写回"
              )}</p>${undoButton(c)}</div>`
          )
          .join("");
  }
  html("navlist", contents || '<div class="empty">暂无条目</div>');
}

export async function refreshHistory(epoch = desk.epoch) {
  const w = desk.workspace;
  const [tasks, log] = await Promise.all([api(scoped("tasks", w)), api(scoped("changes", w))]);
  if (epoch !== desk.epoch) return;
  jobs.history = tasks;
  jobs.changes = log;
  renderNav();
}

function undoButton(c) {
  if (c.undo_of) return '<span class="small">撤销记录</span>';
  return c.undone ||
    jobs.changes.some(x => x.undo_of === c.id && x.status === "committed") ||
    ["undone", "reverted"].includes(c.status)
    ? '<span class="small">已撤销</span>'
    : `<button data-action="undo-change" data-id="${h(c.id)}">撤销此修改</button>`;
}

export function updateGutter() {
  label("gutter", Array.from({ length: editor.value.split("\n").length }, (_, i) => i + 1).join("\n"));
  el("gutter").scrollTop = editor.scrollTop;
}

export function updateStatus() {
  label("save-status", buffer.external ? "外部冲突" : dirty() ? "未保存" : buffer.file ? "已保存" : "");
  el("save-status").classList.toggle("dirty", dirty());
  button("save").disabled = !dirty();
  button("find").disabled = !buffer.file;
  updateFileButton();
  const p = editor.value.slice(0, editor.selectionStart),
    lines = p.split("\n");
  label("cursor", buffer.file ? `Ln ${lines.length} · Col ${[...lines[lines.length - 1]].length + 1}` : "");
}

export function showLibrary(on) {
  toggle("library", on);
  toggle("show-left", !on);
  toggle("left-grip", on);
  el("desk").classList.toggle("without-library", !on);
}

export function resizeLibrary() {
  const grip = el("left-grip");
  const resize = n => {
    const width = Math.max(170, Math.min(n, innerWidth * 0.4)) + "px";
    localStorage.setItem("polya:width:left", width);
    el("desk").style.setProperty("--left", width);
  };
  const saved = localStorage.getItem("polya:width:left");
  if (saved) el("desk").style.setProperty("--left", saved);
  grip.onpointerdown = e => grip.setPointerCapture(e.pointerId);
  grip.onpointermove = e => {
    if (grip.hasPointerCapture(e.pointerId)) resize(e.clientX);
  };
  grip.onpointerup = e => {
    if (grip.hasPointerCapture(e.pointerId)) grip.releasePointerCapture(e.pointerId);
  };
  grip.onkeydown = e => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      resize(el("library").getBoundingClientRect().width + (e.key === "ArrowRight" ? 12 : -12));
    }
  };
}
