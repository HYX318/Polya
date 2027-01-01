// Map claims, manual selections and whole files to source ranges.
import { byteOffset, escaped as h, paragraphSourceRanges } from "../shared/source.js";
import { api, scoped } from "./client.js";
import { editor, el, modal, select, toggle } from "./dom.js";
import { openFile, refreshOutline } from "./files.js";
import { claimReading, claimTitle } from "./labels.js";
import { renderNav } from "./navigation.js";
import { renderReader, setView } from "./preview.js";
import { changeSelection, groupedRanges } from "./ranges.js";
import { renderScope } from "./scope.js";
import { buffer, desk, dirty, reader, scope } from "./state.js";

export async function chooseClaim(id, current) {
  const c = desk.outline.claims.find(c => c.id === id || c.label === id);
  if (!c) return;
  const proofDefault = c.kind !== "remark" && c.proofs.length > 0;
  const dest = proofDefault ? c.proofs[0] : c.statement[0];
  if (dest) {
    const reading = claimReading(c);
    if (c.kind === "remark") reading.ranges = c.statement;
    await openFile(dest.file_id, dest, reading);
    if (!current() || buffer.file?.id !== dest.file_id || dirty()) return;
  }
  selectClaim(c, proofDefault);
}

export function selectClaim(c, proofDefault) {
  scope.claim = c;
  scope.labelTarget = claimTitle(c);
  select("part").value = proofDefault ? "proof" : "statement";
  selectPart(false);
  renderNav();
}

export function selectPart(jump) {
  if (!scope.claim) return;
  const p = select("part").value;
  scope.activeRanges = [
    ...(p === "proof"
      ? scope.claim.proofs
      : p === "statement"
        ? scope.claim.statement
        : scope.claim.statement.concat(scope.claim.proofs)),
  ];
  scope.revision = desk.outline.revision;
  renderScope();
  if (jump && scope.activeRanges.length) {
    const reading = claimReading(scope.claim);
    if (scope.claim.kind === "remark") reading.ranges = scope.activeRanges;
    return openFile(scope.activeRanges[0].file_id, scope.activeRanges[0], reading);
  }
}

export function readParagraphSelection() {
  if (desk.view !== "reader") return;
  const selection = window.getSelection();
  const pane = el("reader-pane");
  scope.selectedParagraphs = [];
  if (
    selection?.rangeCount &&
    !selection.isCollapsed &&
    selection.toString().trim() &&
    pane.contains(selection.anchorNode) &&
    pane.contains(selection.focusNode)
  ) {
    const range = selection.getRangeAt(0);
    const elements = Array.from(pane.querySelectorAll("p[data-tex-start][data-tex-end]"));
    const spans = elements
      .filter(p => range.intersectsNode(p))
      .map(p => ({
        start: Number(p.getAttribute("data-tex-start")),
        end: Number(p.getAttribute("data-tex-end")),
      }));
    scope.selectedParagraphs = paragraphSourceRanges(reader.locations, spans);
    el("selection-bar").querySelector("span").textContent = "按整段选择 · " + spans.length + " 段";
  }
  toggle("selection-bar", scope.selectedParagraphs.length > 0 && !dirty() && !buffer.external);
}

export function selectText(append = false) {
  if (desk.view === "reader") {
    if (!scope.selectedParagraphs.length || dirty() || buffer.external)
      throw new Error("请在当前正文中选中要审阅的段落。");
    changeSelection();
    if (append) scope.keptRanges = groupedRanges();
    scope.claim = null;
    scope.activeRanges = [...scope.selectedParagraphs];
    scope.labelTarget = "正文段落";
    scope.revision = desk.outline.revision;
    renderScope();
    return;
  }
  if (!buffer.file || editor.selectionStart === editor.selectionEnd) throw new Error("请先在源码中选中一段文字。");
  if (dirty() || buffer.external) throw new Error("请先保存或合并当前文件，然后重新选择。");
  changeSelection();
  const start = byteOffset(buffer.raw, editor.selectionStart),
    end = byteOffset(buffer.raw, editor.selectionEnd);
  const r = {
    file_id: buffer.file.id,
    path: buffer.file.path,
    start,
    end,
    line: editor.value.slice(0, editor.selectionStart).split("\n").length,
    revision: buffer.revision,
  };
  if (append) scope.keptRanges = groupedRanges();
  scope.claim = null;
  scope.activeRanges = [r];
  scope.labelTarget = buffer.file.path + " · 手动选区";
  scope.revision = desk.outline.revision;
  renderScope();
}

export function selectCurrentFile() {
  if (!buffer.file || buffer.file.kind !== "tex") return;
  if (dirty() || buffer.external) throw new Error("请先保存或合并当前文件。");
  // A file span uses the original byte offsets. It never expands inputs, even
  // if a theorem or its proof continues in another file.
  const span = desk.outline.whole.find(r => r.file_id === buffer.file.id);
  if (span && span.revision !== buffer.revision) throw new Error("文件已更新，请刷新后重选。");
  scope.wholeSelected = false;
  scope.claim = null;
  scope.keptRanges = [];
  scope.activeRanges = span ? [span] : [];
  scope.labelTarget = (span ? "当前文件 · " : "没有可选正文 · ") + buffer.file.path;
  scope.revision = desk.outline.revision;
  reader.selection =
    span && buffer.file.id === desk.workspace.main_id && desk.outline.whole.length > 1
      ? { title: buffer.file.path, ranges: [span] }
      : null;
  scope.selectedParagraphs = [];
  toggle("selection-bar", false);
  el("scope-options").removeAttribute("open");
  if (desk.view === "pdf" || desk.view === "diff") setView("reader");
  else if (desk.view === "reader") renderReader();
  renderNav();
  renderScope();
}

export async function chooseFull(current) {
  if (!desk.outline) return;
  const rev = desk.outline.revision;
  const ranges = desk.outline.whole;
  await openFile(desk.workspace.main_id, null, null, "reader");
  if (!current() || buffer.file?.id !== desk.workspace.main_id || dirty() || rev !== desk.outline.revision) return;
  scope.wholeSelected = true;
  scope.claim = null;
  scope.keptRanges = [];
  scope.activeRanges = ranges.filter(r => r.end > r.start);
  scope.labelTarget = desk.outline.whole.length > 1 ? "全文 · 含引入文件" : "全文";
  scope.revision = rev;
  renderScope();
}

export async function chooseSection(i, current) {
  const s = desk.outline.sections[i];
  if (!s) return;
  await openFile(s.file_id, s, { title: s.title, ranges: s.ranges || [s], section: true });
  if (!current() || buffer.file?.id !== s.file_id) return;
  scope.claim = null;
  scope.activeRanges = s.ranges || [s];
  scope.labelTarget = s.title || "章节";
  scope.revision = desk.outline.revision;
  renderScope();
}

export function selectStandaloneProof(ranges) {
  scope.claim = null;
  scope.activeRanges = ranges;
  scope.labelTarget = ranges[0].title || "证明";
  scope.revision = desk.outline.revision;
  renderScope();
}

export async function bindProof(i, current) {
  const range = desk.outline.unassigned_proofs[i];
  await openFile(range.file_id, range);
  if (!current() || buffer.file?.id !== range.file_id) return;
  const parts = desk.outline.unassigned_proofs.filter(p => (p.proof_id || p.id) === (range.proof_id || range.id));
  if (!desk.outline.claims.length) return selectStandaloneProof(parts);
  const v = await modal(
    "未归属的证明",
    `<p>${h(range.path)}:${h(
      range.line
    )}</p><label for="bind-claim">手动绑定到</label><select id="bind-claim">${desk.outline.claims
      .map(c => `<option value="${h(c.id)}">${h(c.title || c.label || c.kind)}</option>`)
      .join("")}</select>`,
    [
      ["仅选择证明", "select"],
      ["保存绑定", "bind"],
    ]
  );
  if (!current()) return;
  if (v === "bind") {
    await api(scoped("bindings"), "POST", {
      revision: desk.outline.revision,
      claim_id: select("bind-claim").value,
      proof_range_id: range.id,
    });
    await refreshOutline();
  } else if (v === "select") selectStandaloneProof(parts);
}
