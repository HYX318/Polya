// Load and save source revisions, resolve conflicts and refresh the outline.
import { cleanLines, displayOffset, escaped as h, revealFile, updateRaw } from "../shared/source.js";
import { api, fileURL, scoped } from "./client.js";
import { area, button, editor, el, html, input, label, message, modal, run, toggle } from "./dom.js";
import { basename, claimReading } from "./labels.js";
import { renderNav, updateFilePicker, updateGutter, updateStatus } from "./navigation.js";
import { renderReader, setView } from "./preview.js";
import { renderScope } from "./scope.js";
import { buffer, desk, dirty, expandedFolders, pdf, reader, scope } from "./state.js";

export async function leaveFile() {
  if (!dirty()) return true;
  const result = await modal("当前文件尚未保存", `<p>${h(buffer.file.path)} 有本地修改。</p>`, [
    ["继续编辑", "cancel"],
    ["舍弃本次编辑", "discard"],
    ["保存后继续", "save"],
  ]);
  if (result === "save") {
    await saveFile();
    return !dirty();
  }
  return result === "discard";
}

export async function refreshOutline(epoch = desk.epoch) {
  const o = await api(scoped("outline"));
  if (epoch !== desk.epoch) return;
  const changed = desk.outline && o.revision !== desk.outline.revision;
  desk.outline = o;
  if (typeof o.reading_preamble === "string") {
    reader.mainPreamble = { id: desk.workspace.main_id, revision: o.revision, text: o.reading_preamble };
  } else if (
    reader.mainPreamble?.id !== desk.workspace.main_id ||
    reader.mainPreamble?.revision !== o.revisions[desk.workspace.main_id]
  ) {
    const source = await api(scoped("files/" + encodeURIComponent(desk.workspace.main_id)));
    if (epoch !== desk.epoch) return;
    const begin = source.text.search(/\\begin\s*\{document\}/);
    reader.mainPreamble = {
      id: desk.workspace.main_id,
      revision: source.revision,
      text: begin < 0 ? "" : source.text.slice(0, begin),
    };
  }
  if (changed) {
    if (scope.activeRanges.length || scope.keptRanges.length) {
      scope.activeRanges = [];
      scope.keptRanges = [];
      scope.labelTarget = "";
      scope.claim = null;
      message("原稿已更新，请重新选择润色范围。");
    }
  }
  if (changed && reader.selection) {
    const c = o.claims.find(c => c.id === reader.selection.claimId);
    reader.selection = c ? claimReading(c) : null;
    reader.key = "";
  }
  if (desk.view === "reader") renderReader();
  renderNav();
  renderScope();
}

function setDocument(f, src) {
  buffer.file = f;
  buffer.base = buffer.raw = src.text;
  buffer.revision = src.revision;
  buffer.external = null;
  editor.value = cleanLines(buffer.raw);
  editor.readOnly = false;
  updateGutter();
  toggle("sync-alert", false);
  updateStatus();
}

export async function openFile(id, r = null, selection = null, preferredView = null, leaveConfirmed = false) {
  const f = desk.files.find(f => f.id === id);
  if (!f) return;
  const ticket = ++buffer.request,
    epoch = desk.epoch;
  if (!leaveConfirmed && buffer.file?.id !== id && !(await leaveFile())) return;
  if (ticket !== buffer.request || epoch !== desk.epoch) return;
  const ext = f.path.split(".").pop().toLowerCase();
  if (["pdf", "eps", "png", "jpg", "jpeg"].includes(ext)) {
    buffer.file = null;
    buffer.base = buffer.raw = buffer.revision = "";
    buffer.external = null;
    buffer.selectedResource = id;
    reader.selection = null;
    toggle("selection-bar", false);
    toggle("sync-alert", false);
    if (ext === "pdf") {
      pdf.active = id;
      setView("pdf");
    } else {
      html(
        "resource",
        ext === "eps"
          ? "<p>EPS 文件可用作编译资源。此处提供原文件。</p>"
          : `<img src="${fileURL(id)}" alt="${h(f.path)}">`
      );
      el("resource").insertAdjacentHTML(
        "beforeend",
        `<div><a download href="${fileURL(id)}">下载 ${h(basename(f.path))}</a></div>`
      );
      setView("source");
    }
  } else {
    if (buffer.file?.id !== id) {
      const src = await api(scoped("files/" + encodeURIComponent(id)));
      if (ticket !== buffer.request || epoch !== desk.epoch) return;
      setDocument(f, src);
    }
    buffer.selectedResource = "";
    reader.selection = selection || (r ? { title: r.title || f.path, ranges: [r] } : null);
    setView(preferredView || (desk.view === "source" || desk.view === "split" ? desk.view : "reader"));
    if (r) {
      if (dirty()) {
        message("请先保存当前编辑以定位冻结的范围。", true);
        return;
      }
      const a = displayOffset(buffer.raw, r.start),
        b = displayOffset(buffer.raw, r.end);
      buffer.deferSelection = true;
      editor.setSelectionRange(a, b);
      editor.scrollTop = Math.max(
        0,
        (editor.value.slice(0, a).split("\n").length - 3) * parseFloat(getComputedStyle(editor).lineHeight)
      );
      el("gutter").scrollTop = editor.scrollTop;
      toggle("selection-bar", false);
      setTimeout(() => {
        buffer.deferSelection = false;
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

export async function saveFile() {
  if (!buffer.file || !dirty()) return;
  if (buffer.external) {
    await resolveConflict();
    return;
  }
  const id = buffer.file.id,
    submitted = buffer.raw,
    epoch = desk.epoch;
  let saved;
  try {
    saved = await api(scoped("files/" + id), "PUT", { text: submitted, revision: buffer.revision });
  } catch (err) {
    if (err.status === 409) {
      await syncSource();
      if (buffer.external) {
        await resolveConflict();
        return;
      }
    }
    throw err;
  }
  if (epoch !== desk.epoch || buffer.file?.id !== id) return;
  buffer.base = submitted;
  buffer.revision = saved.revision;
  buffer.external = null;
  updateStatus();
  await refreshOutline();
  message("已保存源文件");
}

export async function syncSource() {
  if (!buffer.file || !desk.workspace) return;
  const epoch = desk.epoch,
    id = buffer.file.id,
    oldRev = buffer.revision;
  const src = await api(scoped("files/" + id));
  if (epoch !== desk.epoch || buffer.file?.id !== id || buffer.revision !== oldRev || src.revision === buffer.revision)
    return;
  if (dirty()) {
    buffer.external = src;
    html("sync-alert", '<b>磁盘上的文件已更改。</b> <button id="merge">比较并合并</button>');
    toggle("sync-alert", true);
    button("merge").onclick = () => run(resolveConflict);
    updateStatus();
  } else {
    const scroll = editor.scrollTop,
      caret = editor.selectionStart;
    setDocument(buffer.file, src);
    editor.setSelectionRange(caret, caret);
    editor.scrollTop = scroll;
    await refreshOutline(epoch);
  }
}

async function resolveConflict() {
  if (!buffer.external) return;
  const ext = buffer.external,
    oldLocal = buffer.raw;
  const action = await modal(
    "外部修改冲突",
    `<label>磁盘版本</label><textarea readonly rows="5">${h(
      ext.text
    )}</textarea><label for="merged">合并结果（初始为本地编辑）</label><textarea id="merged" rows="7">${h(
      buffer.raw
    )}</textarea>`,
    [
      ["返回", "cancel"],
      ["采用磁盘版本", "disk"],
      ["保留合并结果", "merge"],
    ]
  );
  if (action === "disk") {
    setDocument(buffer.file, ext);
    await refreshOutline();
  }
  if (action === "merge") {
    const merged = updateRaw(oldLocal, area("merged").value);
    setDocument(buffer.file, ext);
    buffer.raw = merged;
    editor.value = cleanLines(buffer.raw);
    updateGutter();
    updateStatus();
    message("合并内容已放回编辑器，按保存写入。");
  }
}
