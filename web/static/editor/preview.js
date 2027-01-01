// Render the reader, PDF, draft comparison and source views.
import { comparisonHTML } from "./comparison.js";
import { isSelectable, revertedPatches } from "./draft.js";
import { renderManuscript } from "../shared/reader.js";
import { escaped as h, targetLocation } from "../shared/source.js";
import { api, fileURL, scoped } from "./client.js";
import { el, html, toggle } from "./dom.js";
import { basename, claimTitle, pending, providerNames, reviewMode, zh } from "./labels.js";
import { visibleTask } from "./ranges.js";
import { buffer, desk, dirty, jobs, pdf, reader, scope } from "./state.js";

function readerRefs() {
  return Object.fromEntries(
    (desk.outline?.claims || []).filter(c => c.label && c.number).map(c => [c.label, c.number])
  );
}

function readerOptions(snapshot = null) {
  if (snapshot?.reading_format) return snapshot.reading_format;
  if (snapshot && (snapshot.stale || snapshot.main_id !== desk.workspace?.main_id)) return {};
  return {
    refs: readerRefs(),
    preamble: reader.mainPreamble?.id === desk.workspace?.main_id ? reader.mainPreamble.text : "",
  };
}

export function matchingPDF() {
  const master = desk.files.find(f => f.id === desk.workspace?.main_id);
  if (!master) return null;
  const name = master.path.replace(/\.tex$/i, ".pdf");
  return desk.files.find(f => f.path === name);
}

export function renderReader() {
  if (desk.view !== "reader") return;
  const pane = el("reader-pane");
  if (!buffer.file || !desk.workspace) {
    reader.request++;
    reader.key = "";
    reader.locations = [];
    pane.textContent = "从大纲中选择要阅读的章节或定理。";
    return;
  }
  const selection = dirty() ? null : reader.selection;
  const isFullPaper = !selection && !dirty() && buffer.file.id === desk.workspace.main_id;
  const key = JSON.stringify([
    desk.epoch,
    buffer.file.id,
    buffer.revision,
    desk.outline?.revision,
    selection,
    reader.mainPreamble?.revision,
    readerRefs(),
    dirty() ? buffer.raw : null,
  ]);
  if (reader.key === key) return;
  reader.key = key;
  reader.locations = [];
  scope.selectedParagraphs = [];
  toggle("selection-bar", false);
  const request = ++reader.request;
  const documentFile = buffer.file;
  const localText = buffer.raw;
  const localRevision = buffer.revision;
  const options = readerOptions();
  const ranges = selection?.ranges || (isFullPaper && desk.outline?.reading_order) || [];
  const heading = selection?.title || documentFile.path;
  const show = (source, locations) => {
    if (reader.request !== request || desk.view !== "reader") return;
    reader.locations = locations;
    pane.innerHTML = `<article class="paper-sheet"><header class="reading-heading"><h1 class="reader-title">${h(heading)}</h1></header>${renderManuscript(source, options)}</article>`;
    pane.scrollTop = 0;
  };
  if (!ranges.length) {
    show(localText, [
      {
        from: 0,
        to: localText.length,
        text: localText,
        start: 0,
        line: 1,
        file_id: buffer.file.id,
        path: buffer.file.path,
        revision: buffer.revision,
      },
    ]);
    return;
  }
  // Only read the files containing these ranges. Keep disjoint proof blocks separate.
  pane.innerHTML = '<p class="empty">正在读取原文…</p>';
  const epoch = desk.epoch;
  const load = async () => {
    const sources = new Map();
    const encoder = new TextEncoder();
    await Promise.all(
      [...new Set(ranges.map(r => r.file_id))].map(async id => {
        const source =
          id === documentFile.id
            ? { text: localText, revision: localRevision }
            : await api(scoped("files/" + encodeURIComponent(id)));
        sources.set(id, { bytes: encoder.encode(source.text), revision: source.revision });
      })
    );
    if (epoch !== desk.epoch || reader.request !== request || desk.view !== "reader") return;
    const decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
    const locations = [];
    let offset = 0;
    const parts = ranges.map((r, i) => {
      const source = sources.get(r.file_id);
      if (source.revision !== r.revision || r.end > source.bytes.length)
        throw new Error("所选段落对应的源版本已更新，请从大纲重新定位。");
      const previous = ranges[i - 1];
      const separate =
        previous &&
        !isFullPaper &&
        !selection?.section &&
        (previous.kind !== r.kind || (r.kind === "proof" && previous.proof_id !== r.proof_id));
      const separator = separate ? "\n\n" : "";
      offset += separator.length;
      const text = decoder.decode(source.bytes.subarray(r.start, r.end));
      locations.push({ ...r, from: offset, to: offset + text.length, text });
      offset += text.length;
      return separator + text;
    });
    show(parts.join(""), locations);
  };
  load().catch(error => {
    if (request === reader.request && desk.view === "reader") {
      pane.textContent = error.message;
      reader.key = "";
    }
  });
}

export function setView(v) {
  const previous = desk.view;
  desk.view = v;
  if (v !== previous) {
    reader.key = "";
    reader.request++;
  }
  el("views")
    .querySelectorAll("button")
    .forEach(b => {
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
  toggle("text-wrap", !!buffer.file);
  toggle("resource", !!buffer.selectedResource);
  for (const id of ["find", "save", "cursor"]) toggle(id, showSource && !!buffer.file);
  toggle("save-status", (showSource && !!buffer.file) || dirty() || !!buffer.external);
  if (!showSource) {
    toggle("selection-bar", false);
    toggle("searchbar", false);
  }
  if (v === "reader") renderReader();
  if (v !== "reader") {
    scope.selectedParagraphs = [];
    el("selection-bar").querySelector("span").textContent = "选区";
  }
  toggle("setup", v !== "draft");
  toggle("build-bar", v !== "draft");
  el("scope-options").removeAttribute("open");
  if (v === "draft") renderDraft();
  if (v === "pdf" || v === "split") renderPDF();
  if (v === "diff") renderDiff();
}

export function renderPDF() {
  const f = desk.files.find(x => x.id === pdf.active) || (!pdf.build.pdf_url && matchingPDF());
  const url = f ? fileURL(f.id) : pdf.build.pdf_url;
  const stamp = f
    ? "已有 PDF · " + f.path
    : `编译版本 ${String(pdf.build.source_revision || "").slice(0, 10)} · ${
        pdf.build.pdf_time || pdf.build.time || ""
      }${pdf.build.stale ? " · 已过期" : ""}`;
  const key = url + "|" + stamp;
  if (key === pdf.shown && el("pdf-pane").firstChild) return;
  pdf.shown = key;
  html(
    "pdf-pane",
    url
      ? `<div class="pdf-title">${h(stamp)} <a target="_blank" rel="noopener" href="${h(
          url
        )}">独立打开</a></div><iframe title="稿件 PDF 预览" src="${h(url)}"></iframe>`
      : '<div class="empty">尚无 PDF 预览。可从文件树选择已有 PDF，或编译追踪主文件。</div>'
  );
}

export function renderDiff() {
  const current = visibleTask();
  const patches = current?.status === "completed" ? comparedPatches(current) : [];
  html(
    "diff-pane",
    patches.length
      ? patches
          .map((p, i) => `<div><h3 class="section-title">改动 ${i + 1} · ${h(zh(p.status))}</h3>${diff(p)}</div>`)
          .join("")
      : '<p class="empty">当前任务还没有候选修改。</p>'
  );
}

export function diff(p) {
  const after = p.after === "" ? '<span class="compact">删除原文</span>' : h(p.after);
  return `<div class="diff-label">原文</div><pre class="diff del" aria-label="原文">${h(p.before)}</pre>
    <div class="diff-label">改文</div><pre class="diff ins" aria-label="改文">${after}</pre>`;
}

function draftTargetTitle(target, t = jobs.task) {
  const frozenClaim = t.reading_claims?.find(c => c.target_ids.includes(target.id));
  if (frozenClaim) return frozenClaim.title + " · 证明";
  const owner =
    t.main_id === desk.workspace?.main_id &&
    desk.outline?.claims.find(c => [...c.statement, ...c.proofs].some(r => r.id === target.range_id));
  if (!owner) {
    const env = /^\s*\\begin\s*\{(remark|rem|rmk)\}/.exec(target.text || "");
    if (env) return "Remark" + (target.title && !target.title.includes("（无标签）") ? " · " + target.title : "");
    return target.title || basename(target.path);
  }
  const title = claimTitle(owner);
  return owner.proofs.some(r => r.id === target.range_id) ? title + " · 证明" : title;
}

export function taskScopeTitle(t) {
  if (t.review_scope === "whole") return "全文润色";
  const r = t.targets[0];
  if (!r) return "历史任务";
  const name = draftTargetTitle(r, t);
  return name + (t.targets.length > 1 ? " 等 " + t.targets.length + " 段" : "");
}

export function readyIds() {
  return (visibleTask()?.patches || [])
    .filter(p => p.status === "ready" && isSelectable(p, jobs.task.patches))
    .map(p => p.id);
}

export function comparedPatches(t) {
  return t.patches.filter(
    p => p.before !== p.after && (p.status === "accepted" || (p.status === "ready" && isSelectable(p, t.patches)))
  );
}

export function renderDraft() {
  const t = visibleTask();
  if (!t) {
    html("draft-pane", '<p class="empty">选择证明后即可润色，也可以从历史打开已有对照。</p>');
    return;
  }
  const title = h(taskScopeTitle(t));
  const sameMain = t.main_id === desk.workspace.main_id;
  const unchanged = t.status === "completed" && !comparedPatches(t).length;
  if (t.status !== "completed" || unchanged) {
    const active = pending(t);
    const retry = sameMain && !t.stale && t.mode === reviewMode && !active && !unchanged;
    const status = active
      ? "正在润色…"
      : unchanged
        ? t.provider === "demo"
          ? "这段原文没有对应的离线改稿。"
          : "本次未改动原文。"
        : t.status === "cancelled"
          ? "已取消润色，原稿未改动。"
          : t.mode === reviewMode
            ? t.summary
            : "这次任务没有可用的润色稿。";
    const action = active
      ? '<button data-action="cancel-task">取消</button>'
      : retry
        ? '<button data-action="retry">重新润色 · ' + h(providerNames[t.provider]) + "</button>"
        : '<button data-view="reader">返回原稿</button>';
    html(
      "draft-pane",
      '<div class="draft-state"><strong>' +
        title +
        '</strong><p role="status">' +
        h(status) +
        "</p>" +
        action +
        "</div>"
    );
    return;
  }
  const patches = comparedPatches(t);
  const unsaved = dirty() || buffer.external;
  const undone = revertedPatches(t, jobs.changes);
  const hasReady = readyIds().length > 0;
  const historical = t.mode === reviewMode && t.provider !== "demo" && !t.polish_review && hasReady;
  const canWrite = sameMain && t.edit_scope !== "none" && !historical && !t.stale && !unsaved && !jobs.writingDraft;
  const actions = historical
    ? '<span class="small">旧版对照 · 仅预览</span>'
    : t.edit_scope === "none"
      ? '<span class="small">仅预览</span>'
      : hasReady
        ? '<button class="primary" data-action="apply-picked" ' + (canWrite ? "" : "disabled") + ">写回润色稿</button>"
        : '<span class="small">' + (undone.size ? "已撤销写回" : "已写回") + "</span>";
  const warning = !sameMain
    ? "请切回原主文件后再写回。"
    : t.stale && hasReady
      ? "原稿已更新。这里保留原来的对照，请重新选择当前版本润色。"
      : unsaved
        ? "请先保存或合并编辑器中的改动。"
        : "";
  const options = readerOptions(t);
  const bodies = patches
    .map(p => {
      const target = t.targets.find(r => r.id === p.target_id);
      const caption =
        patches.length > 1 && target
          ? '<h3 class="draft-target-title">' +
            h(draftTargetTitle(target, t) + " · " + targetLocation(target, p.before)) +
            "</h3>"
          : "";
      return (
        '<section class="draft-passage">' +
        caption +
        comparisonHTML(p.before, p.after, options, jobs.highlight) +
        "</section>"
      );
    })
    .join("");
  html(
    "draft-pane",
    `<div class="draft-toolbar">
    <strong class="draft-title">${title}${t.provider === "demo" ? " <small>离线示例</small>" : ""}</strong>
    <div class="draft-actions">
      <button aria-pressed="${jobs.highlight}" data-action="toggle-highlight">${jobs.highlight ? "隐藏高亮" : "显示高亮"}</button>
      <button data-action="copy-tex">复制 TeX</button>${actions}
    </div>
    </div>${warning ? '<p class="warning">' + h(warning) + "</p>" : ""}${bodies}`
  );
}
