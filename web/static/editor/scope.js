// Render the scope controls and ignore stale navigation requests.
import { escaped as h } from "../shared/source.js";
import { button, el, html, label, select, toggle } from "./dom.js";
import { pending, providerNames, scopeUpgradeNote } from "./labels.js";
import { updateFileButton } from "./navigation.js";
import { renderDiff, setView } from "./preview.js";
import {
  changeSelection,
  chosenRanges,
  groupedRanges,
  includesWholePaper,
  instructionParts,
  readonlyMode,
  visibleTask,
} from "./ranges.js";
import { buffer, desk, jobs, needsReviewServer, scope, trackedSource } from "./state.js";

export async function navigateSelection(action) {
  changeSelection();
  const epoch = desk.epoch,
    version = scope.version;
  scope.claim = null;
  scope.activeRanges = [];
  scope.labelTarget = "";
  scope.revision = scope.keptRanges.length ? desk.outline?.revision || "" : "";
  scope.selecting = true;
  renderScope();
  const current = () => epoch === desk.epoch && version === scope.version;
  try {
    await action(current);
  } finally {
    if (current()) {
      scope.selecting = false;
      renderScope();
    }
  }
}

export function renderScope() {
  const parts = scope.claim
    ? select("part").value === "proof"
      ? scope.claim.proofs
      : select("part").value === "statement"
        ? scope.claim.statement
        : scope.claim.statement.concat(scope.claim.proofs)
    : [];
  label(
    "target-name",
    scope.selecting ? "正在定位所选原文…" : scope.labelTarget || "从大纲选择证明，或在正文中划选段落"
  );
  el("target-name").title = scope.labelTarget;
  toggle("part", !!scope.claim);
  toggle("keep-target", !!scope.claim);
  if (scope.claim) {
    html(
      "pieces",
      parts.length
        ? parts
            .map(
              r =>
                `<label class="check"><input type="checkbox" data-piece="${h(r.id)}" ${
                  scope.activeRanges.some(a => a.id === r.id) ? "checked" : ""
                }><span class="piece">${h(r.title || r.path)} · ${h(r.path)}:${h(r.line)}</span></label>`
            )
            .join("")
        : '<p class="small">未匹配独立证明。可选取原文，或在大纲中绑定未归属证明。</p>'
    );
    const deps = (scope.claim.refs || [])
      .map(k => ["引用", k])
      .concat((scope.claim.referenced_by || []).map(k => ["被引用", k]));
    if (deps.length)
      el("pieces").insertAdjacentHTML(
        "beforeend",
        `<details class="compact"><summary>源码显式引用 · ${deps.length}</summary>${deps
          .map(([what, k]) => `<button data-action="claim" data-id="${h(k)}">${what} · ${h(k)}</button>`)
          .join("")}</details>`
      );
  } else {
    html(
      "pieces",
      scope.activeRanges.map(r => `<div class="piece">${h(r.path)} · [${h(r.start)}, ${h(r.end)})</div>`).join("")
    );
  }
  toggle("kept-targets", !!scope.keptRanges.length);
  if (scope.keptRanges.length)
    html(
      "kept-targets",
      "已追加 " +
        h(scope.keptRanges.map(r => (r.title || r.path) + " · " + r.path + ":" + r.line).join("、")) +
        ' <button data-action="clear-kept">清空追加</button>'
    );
  const rr = chosenRanges();
  const whole = includesWholePaper(rr);
  const selectedFile = !whole && rr.length === 1 && rr[0].kind === "file";
  const root = trackedSource();
  updateFileButton();
  label("whole", desk.outline?.whole.length > 1 ? "选择全文（含引入文件）" : "选择全文");
  const provider = select("provider").value;
  const demo = provider === "demo";
  const warning = needsReviewServer()
    ? scopeUpgradeNote
    : demo
      ? ""
      : !desk.session.math_writing.available
        ? desk.session.math_writing.reason
        : !desk.session.providers.available
          ? desk.session.providers.reason
          : "";
  toggle("scope-upgrade", !!warning);
  label("scope-upgrade", warning);
  const context = whole
    ? "全文正文"
    : (selectedFile ? "当前文件正文" : "所选段落") + "、对应陈述、同一证明及相关上文与引用";
  const scopeNote =
    selectedFile && root && root.id !== rr[0].file_id
      ? "仅润色 " + rr[0].path + "，上下文来自 " + root.path + "。"
      : "";
  const details =
    !rr.length || scope.selecting
      ? ""
      : demo
        ? "离线示例只使用预先写好的改文，不调用模型。"
        : scopeNote +
          "点击后将" +
          context +
          "、写作要求和 math-writing 交给 " +
          providerNames[provider] +
          " 润色。有改动时独立复核，必要时自动返修。原稿暂不改动。";
  label("read-scope", details);
  toggle("read-scope", !!details);
  label("edit-scope", rr.length ? "选区 · " + rr.map(r => r.path + ":" + (r.line || "选区")).join("、") : "");
  label(
    "narrow-note",
    readonlyMode()
      ? "仅生成对照，禁止写回原稿。"
      : instructionParts().length
        ? rr.length
          ? "仅提交指定的分项。"
          : "请确认所选段落的序号。"
        : groupedRanges().length !== rr.length
          ? "已排除受保护的陈述。"
          : ""
  );
  const shown = visibleTask();
  const working = pending(shown);
  label("start", working ? "查看进度" : jobs.submitting ? "提交中…" : demo ? "查看对照" : "一键润色");
  button("start").disabled =
    jobs.submitting ||
    scope.selecting ||
    buffer.switching ||
    !desk.workspace?.main_id ||
    (!working && (!rr.length || !!warning));
  button("comparison-tab").disabled = !shown;
  if (desk.view === "draft" && !shown) setView("reader");
  if (desk.view === "diff") renderDiff();
}
