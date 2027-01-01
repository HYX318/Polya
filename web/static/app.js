// Bind the editor controls, initialize the session and poll for changes.
import { watchComparisons } from "./editor/comparison.js";
import { compilePDF, logDialog, optionsDialog, refreshBuild, showBuild } from "./editor/build.js";
import { api, scoped } from "./editor/client.js";
import { area, button, dialog, editor, el, html, input, label, message, run, select, toggle } from "./editor/dom.js";
import { openFile, refreshOutline, saveFile, syncSource } from "./editor/files.js";
import { pending, providerNames, reviewMode } from "./editor/labels.js";
import {
  refreshHistory,
  renderFilePicker,
  renderNav,
  renderRecent,
  resizeLibrary,
  showLibrary,
  updateFilePicker,
  updateGutter,
  updateStatus,
} from "./editor/navigation.js";
import { readyIds, renderDraft, setView } from "./editor/preview.js";
import { changeSelection, groupedRanges, visibleTask } from "./editor/ranges.js";
import { navigateSelection, renderScope } from "./editor/scope.js";
import {
  bindProof,
  chooseClaim,
  chooseFull,
  chooseSection,
  readParagraphSelection,
  selectCurrentFile,
  selectPart,
  selectText,
} from "./editor/selection.js";
import { buffer, desk, dirty, expandedFolders, jobs, pdf, scope } from "./editor/state.js";
import { applyIds, assignTask, copyPolished, loadTask, startTask, undoChange } from "./editor/tasks.js";
import { chooseFile, enter, openWorkspace, showWelcome } from "./editor/workspace.js";
import { escaped as h, updateRaw } from "./shared/source.js";

let polling = false;
let pollCount = 0;
el("dialog-actions").onclick = e => {
  const b = /** @type {HTMLElement} */ (e.target).closest("button");
  if (b) dialog.close(b.dataset.value);
};
button("close-dialog").onclick = () => dialog.close();
el("dialog-form").onsubmit = e => e.preventDefault();
el("reader-pane").addEventListener("pointerup", readParagraphSelection);
el("reader-pane").addEventListener("keyup", readParagraphSelection);
watchComparisons(el("draft-pane"));

async function onAction(action, id) {
  if (action === "folder") {
    if (!expandedFolders.delete(id)) expandedFolders.add(id);
    renderNav();
    const folder = el("navlist").querySelector(`[data-action="folder"][data-id="${CSS.escape(id)}"]`);
    if (folder instanceof HTMLElement) folder.focus({ preventScroll: true });
    return;
  }
  if (action === "jump-claim") {
    const c = desk.outline.claims.find(c => c.id === id);
    if (c?.statement[0]) await openFile(c.statement[0].file_id, c.statement[0]);
    return;
  }
  if (action === "file") return chooseFile(id);
  if (action === "claim") return navigateSelection(current => chooseClaim(id, current));
  if (action === "equation")
    return navigateSelection(async current => {
      const r = desk.outline.equations[Number(id)];
      await openFile(r.file_id, r);
      if (current() && buffer.file?.id === r.file_id && !dirty()) {
        scope.claim = null;
        scope.activeRanges = [r];
        scope.labelTarget = r.label;
        scope.revision = desk.outline.revision;
      }
    });
  if (action === "section") return navigateSelection(current => chooseSection(Number(id), current));
  if (action === "unassigned") return navigateSelection(current => bindProof(Number(id), current));
  if (action === "bib") {
    const b = desk.outline.bibliography[+id];
    if (b.file_id) return openFile(b.file_id, b.start != null ? b : null);
    return;
  }
  if (action === "task") {
    changeSelection(false);
    const version = scope.version;
    scope.selecting = true;
    renderScope();
    try {
      const epoch = desk.epoch;
      const t = await api(scoped("tasks/" + id));
      if (epoch !== desk.epoch || version !== scope.version) return;
      scope.selecting = false;
      assignTask(t, true);
    } finally {
      if (version === scope.version) {
        scope.selecting = false;
        renderScope();
      }
    }
    return;
  }
  if (action === "clear-kept") {
    changeSelection();
    scope.keptRanges = [];
    renderScope();
    return;
  }
  if (action === "jump-target") {
    const r = jobs.task.targets.find(r => r.id === id);
    if (r) {
      if (jobs.task.stale) {
        await openFile(r.file_id);
        message("任务依据已过期，已定位到当前文件。");
      } else await openFile(r.file_id, r);
    }
    return;
  }
  if (action === "toggle-highlight") {
    jobs.highlight = !jobs.highlight;
    renderDraft();
    const button = el("draft-pane").querySelector("button[data-action=toggle-highlight]");
    if (button instanceof HTMLElement) button.focus({ preventScroll: true });
    return;
  }
  if (action === "apply-picked") return applyIds(readyIds());
  if (action === "undo-change") return undoChange(id);
  if (action === "copy-tex") return copyPolished();
  if (action === "cancel-task") {
    if (!visibleTask()) return;
    const previous = jobs.task.id,
      version = scope.version;
    const t = await api(scoped("tasks/" + jobs.task.id + "/cancel"), "POST", {});
    if (previous !== jobs.task?.id || version !== scope.version) return;
    if (t.id) assignTask(t);
    else await loadTask(jobs.task.id);
    await refreshHistory();
    renderScope();
    return;
  }
  if (action === "retry") {
    if (
      !visibleTask() ||
      pending(jobs.task) ||
      jobs.submitting ||
      jobs.task.stale ||
      jobs.task.main_id !== desk.workspace.main_id
    )
      return;
    const previous = jobs.task.id,
      version = scope.version,
      epoch = desk.epoch;
    jobs.submitting = true;
    try {
      const t = await api(scoped("tasks/" + jobs.task.id + "/retry"), "POST", {
        mode: reviewMode,
        web_search: false,
        consent: jobs.task.provider !== "demo",
      });
      if (previous !== jobs.task?.id || version !== scope.version) return;
      assignTask(t, true);
      await refreshHistory();
    } finally {
      if (epoch === desk.epoch) {
        jobs.submitting = false;
        renderScope();
      }
    }
  }
}
document.addEventListener("click", e => {
  const b = /** @type {Element} */ (e.target)?.closest("button");
  if (!b) return;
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
    desk.nav = a.nav;
    renderNav();
    if (desk.nav === "history") run(refreshHistory);
    return;
  }
  if (a.view) {
    setView(a.view);
    return;
  }
  if (a.recent) {
    const w = desk.recent.find(w => w.id === a.recent);
    if (w) run(() => openWorkspace(w.path));
    return;
  }
  if (a.forget) {
    run(async () => {
      await api("/api/workspaces/" + a.forget, "DELETE");
      desk.recent = await api("/api/workspaces");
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
    const r = scope.claim?.statement.concat(scope.claim.proofs).find(r => r.id === box.dataset.piece);
    if (!r) return;
    changeSelection();
    scope.activeRanges = scope.activeRanges.filter(a => a.id !== r.id);
    if (box.checked) scope.activeRanges.push(r);
    renderScope();
    if (box.checked) run(() => openFile(r.file_id, r));
  }
});
el("open-form").onsubmit = e => {
  e.preventDefault();
  run(() => openWorkspace(input("path").value.trim()));
};
button("example").onclick = () =>
  run(async () => {
    await openWorkspace(desk.session.dini_example);
    if (!desk.workspace || desk.workspace.path !== desk.session.dini_example || select("provider").value !== "demo")
      return;
    const saved = jobs.history.find(
      t =>
        t.main_id === desk.workspace.main_id &&
        t.mode === "polish" &&
        t.provider === "demo" &&
        t.status === "completed" &&
        t.patches.length &&
        t.targets.some(r => r.text.includes("\\begin{proof}"))
    );
    if (saved && (saved.revision === desk.outline.revision || saved.changes.length)) {
      await loadTask(saved.id, true);
      return;
    }
    const dini = desk.outline.claims.find(c => c.label === "thm:dini");
    if (!dini?.proofs.length) return;
    if (scope.claim !== dini) await navigateSelection(current => chooseClaim(dini.id, current));
    if (
      scope.claim === dini &&
      desk.workspace?.path === desk.session.dini_example &&
      select("provider").value === "demo"
    )
      await startTask();
  });
button("multi-example").onclick = () => run(() => openWorkspace(desk.session.example));
button("pick-folder").onclick = () => run(() => openWorkspace());
button("pick-file").onclick = () => run(() => openWorkspace(undefined, "file"));
button("home").onclick = () => run(showWelcome);
select("main").onchange = () =>
  run(async () => {
    const id = select("main").value;
    updateFilePicker();
    if (id) await chooseFile(id);
  });
button("start").onclick = () => run(() => (pending(visibleTask()) ? setView("draft") : startTask()));
select("provider").onchange = renderScope;
area("instructions").oninput = () => {
  if (!scope.selecting) changeSelection(false);
  renderScope();
};
select("part").onchange = () =>
  run(() => {
    changeSelection();
    return selectPart(true);
  });
button("keep-target").onclick = () => {
  scope.keptRanges = groupedRanges();
  message("已追加到润色范围，可继续选择其他目标。");
  renderScope();
};
button("whole").onclick = () => run(() => navigateSelection(chooseFull));
button("current-file").onclick = () =>
  run(() => {
    changeSelection();
    selectCurrentFile();
  });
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
  if (!q) return;
  const p = editor.value.indexOf(q, editor.selectionEnd),
    i = p >= 0 ? p : editor.value.indexOf(q);
  if (i < 0) {
    message("未找到匹配文本");
    return;
  }
  editor.focus();
  editor.setSelectionRange(i, i + q.length);
  editor.scrollTop = Math.max(
    0,
    (editor.value.slice(0, i).split("\n").length - 3) * parseFloat(getComputedStyle(editor).lineHeight)
  );
};
editor.oninput = () => {
  buffer.raw = updateRaw(buffer.raw, editor.value);
  updateGutter();
  updateStatus();
};
editor.onscroll = () => {
  el("gutter").scrollTop = editor.scrollTop;
};

const checkSelection = () => {
  if (buffer.deferSelection) return;
  toggle(
    "selection-bar",
    !!buffer.file && editor.selectionStart !== editor.selectionEnd && (desk.view === "source" || desk.view === "split")
  );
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
  if (!desk.workspace || dialog.open || !(e.metaKey || e.ctrlKey)) return;
  if (e.key.toLowerCase() === "s") {
    e.preventDefault();
    run(saveFile);
  }
  if (e.key.toLowerCase() === "f" && (desk.view === "source" || desk.view === "split")) {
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
  if (!desk.workspace || !desk.workspace.main_id || polling || jobs.submitting || buffer.switching || dialog.open)
    return;
  polling = true;
  const epoch = desk.epoch;
  try {
    await syncSource();
    if (epoch !== desk.epoch) return;
    if (jobs.task) {
      const id = jobs.task.id,
        t = await api(scoped("tasks/" + id));
      if (epoch !== desk.epoch || jobs.task?.id !== id) return;
      const signature =
        t.version +
        ":" +
        t.status +
        ":" +
        t.events?.length +
        ":" +
        String(t.stale) +
        ":" +
        t.patches?.map(p => p.status).join();
      if (signature !== jobs.version) {
        assignTask(t);
        renderScope();
        await refreshHistory(epoch);
      }
    }
    if (++pollCount % 3 === 0 && epoch === desk.epoch) {
      const o = await api(scoped("outline"));
      if (epoch !== desk.epoch) return;
      if (o.revision !== desk.outline?.revision) {
        await refreshOutline(epoch);
        await refreshBuild(epoch);
      }
      const fs = await api(scoped("files"));
      if (epoch !== desk.epoch) return;
      if (JSON.stringify(fs) !== JSON.stringify(desk.files)) {
        desk.files = fs;
        renderFilePicker();
        showBuild();
        renderNav();
      }
      if (pdf.build?.status === "running") await refreshBuild(epoch);
    }
  } catch (e) {
    if (epoch === desk.epoch) message("同步中断 · " + e.message, true);
  } finally {
    polling = false;
  }
}

async function init() {
  desk.session = /** @type {import("../contracts").Session} */ (await api("/api/session"));
  const p = desk.session.providers;
  const realProvider = desk.session.real_provider || "codex";
  const remoteOption = select("provider").options[1];
  remoteOption.value = realProvider;
  remoteOption.text = providerNames[realProvider];
  const ready = realProvider === "openai" ? "已配置" : "已登录";
  label("codex-status", providerNames[realProvider] + " " + (p.available ? ready : "不可用"));
  el("codex-status").title = p.reason || p.version || "";
  html(
    "engine",
    (desk.session.engines || []).map(e => `<option>${h(e)}</option>`).join("") || "<option>无 TeX 引擎</option>"
  );
  desk.recent = await api("/api/workspaces");
  renderRecent();
  const active = localStorage.getItem("polya:active"),
    w = desk.recent.find(w => w.id === active);
  if (w) await enter(w);
  button("example").disabled = !desk.session.dini_example;
  button("multi-example").disabled = !desk.session.example;
  button("open").disabled = false;
  button("pick-folder").disabled = false;
  button("pick-file").disabled = false;
  setInterval(tick, 1200);
}
run(init);
