// Shared, deterministic rendering helpers. All workspace text is untrusted.
import { escaped } from "../shared/source.js";
export { escaped as esc };
const e = escaped;

const strokes = {
  plus: "M12 5v14M5 12h14",
  folder: "M3 18V6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1ZM3 10h18",
  overview: "M4 4h6v7H4z M14 4h6v4h-6z M4 15h6v5H4z M14 12h6v8h-6z",
  brief: "M5 3h10l4 4v14H5z M14 3v5h5M9 12h6M9 16h4",
  sources: "M5 4v16M9 4v16M13 5l4-1 3 15-4 1z",
  claims: "M9 4h6v5H9z M3 15h6v5H3z M15 15h6v5h-6z M12 9v3H6v3M12 12h6v3",
  reviews: "M12 3l8 3v6c0 4-5 8-8 9-3-1-8-5-8-9V6z M9 12l2 2 4-4",
  paper: "M3 5q5-2 9 1v14q-4-3-9-1zM12 6q4-3 9-1v14q-5-2-9 1",
  versions: "M4 11a8 8 0 1 1 2 7M3 5l1 6 5-2 M12 7v6l3 2",
  usage: "M3 3v17h18M8 16v-5M13 16V5M18 16V8",
  settings: "M4 7h7m4 0h5M4 17h3m4 0h9 M11 5h4v4h-4zM7 15h4v4H7z",
  play: "M7 4v16l13-8z",
  pause: "M8 5v14M16 5v14",
  report: "M5 3h14v18H5zM9 8h6M9 12h6M9 16h3",
  refresh: "M3 11a9 9 0 0 1 16-4l1 2m0-6v6h-6 M21 13a9 9 0 0 1-16 4l-1-2m0 6v-6h6",
  upload: "M5 14v5h14v-5M12 15V4M7 9l5-5 5 5",
  download: "M5 15v5h14v-5M12 3v12M7 10l5 5 5-5",
  close: "M6 6l12 12M18 6 6 18",
  done: "M4 12l5 5L20 6",
  next: "M4 12h16m-6-6 6 6-6 6",
  back: "M20 12H4m6-6-6 6 6 6",
  edit: "m4 16-1 5 5-1L21 7l-4-4zM14 6l4 4",
  copy: "M8 8h12v13H8z M4 16V4h12",
  lock: "M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3M12 14v3",
  alert: "M12 3 2 20h20zM12 9v4M12 16v.5",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 11v5M12 7v.5",
};
export function icon(name) {
  return strokes[name]
    ? `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${strokes[name]}"/></svg>`
    : "";
}

export const labels = {
  ready: "待启动",
  running: "运行中",
  paused: "已暂停",
  interrupted: "意外中断",
  conflict: "版本冲突",
  accepted: "作者已验收",
  partial: "部分成果",
  refuted: "反例否定",
  awaiting_acceptance: "待作者验收",
  needs_input: "待补充",
  pause_requested: "已请求暂停",
  collect: "收集文献",
  catalogue: "筛选书目",
  retrieve: "获取原文",
  literature: "研读文献",
  lookup: "定向查找",
  source_review: "独立核对来源",
  explore: "数学探索",
  plan: "设计路线",
  prove: "构造证明",
  referee: "独立数学审稿",
  prior_review: "文献溯源",
  prior_lookup: "溯源补查原文",
  prior_source_review: "独立核实出处",
  write: "论文写作",
  paper_review: "全文数学审稿",
  polish: "语言润色",
  polish_review: "独立润色复核",
  compile: "编译与版面",
  probe: "连通测试",
  reviewed: "复核通过",
  pending: "待证",
  candidate: "候选证明",
  gap: "证明缺口",
  conjecture: "猜想",
  verified: "已核对",
  rejected: "定位失败",
  disputed: "核对有疑点",
  unverified: "未核实",
  direct: "直接引用",
  bridge: "需桥接论证",
  method: "借用方法",
  related: "相关但不适用",
  unrelated: "不适用",
  unknown: "尚未核实",
  viable: "可行路线",
  failed: "失败",
  abandoned: "已放弃",
  selected: "已选",
  target: "目标命题",
  lemma: "引理",
  ok: "已返回",
  inflight: "请求中",
  error: "实质错误",
  scope: "范围偏移",
  citation: "需补引用",
  standard: "标准推导",
  writing: "写作问题",
  clear: "通过",
  revise: "需返修",
  rethink: "调整路线",
  refute: "存在反例",
  covered: "已覆盖",
  outside_counterexample: "反例未涉及，仍待判定",
  missing: "缺少论证",
  full_text: "已存原文",
  unavailable: "缺少原文",
  local: "本机资料",
  crossref: "Crossref",
  arxiv: "arXiv",
  download_arxiv: "下载 arXiv 原文",
  share_arxiv: "分享 arXiv 原文",
  polished: "润色稿",
  draft: "初稿",
};
export const label = value => (Object.hasOwn(labels, value) ? labels[value] : String(value ?? "—"));
export const viaCodex = config => config?.provider === "codex";
export const providerName = config => (viaCodex(config) ? "Codex 订阅" : "OpenAI API");
export function subscriptionTimeout(m, config = m.config) {
  const last = m.calls?.at(-1);
  if (
    !viaCodex(config) ||
    !viaCodex(last) ||
    !last?.timed_out ||
    last.status !== "failed" ||
    !["paused", "ready"].includes(m.status?.status) ||
    m.activity?.active
  )
    return "";
  const stage = last.role === "polish_review" ? "polish" : last.role;
  if (stage !== m.state?.stage) return "";
  const elapsed = last.elapsed_seconds == null ? "" : "，历时 " + fmt(last.elapsed_seconds) + " 秒";
  const cap = last.timeout_seconds == null ? "" : "，当时上限 " + fmt(last.timeout_seconds) + " 秒";
  const task = stage === "paper_review" ? currentStage(m.state, config) : label(last.role);
  return (
    "上次 " +
    task +
    " #" +
    last.id +
    " 超时" +
    elapsed +
    cap +
    "。当前单次上限 " +
    fmt(config.timeout_seconds) +
    " 秒。恢复会发起新调用，请先核对超时和推理级别。"
  );
}
// The local filename identifies a file in the UI but is never submitted as its publication title.
export const sourceName = doc => doc.title || doc.filename || doc.id;
export const purposeOf = (doc, m) => doc?.purpose || m.doctor?.sources?.[doc?.id]?.purpose;
export function sourcePurpose(purpose) {
  return purpose === "model" ? "模型参考 · 不可引用" : purpose === "reference" ? "参考文献" : "自动";
}
export const exhaustive = config => config?.literature_mode === "exhaustive";
// A mode change does not undo lookups and nominations already in progress.
export const bulkReading = (config, state) => exhaustive(config) && !state.inquiries?.length && !state.pending_plan;
export const lookupReturn = row => (row?.return_to === "plan" ? "plan" : "explore");
export function readingPolicy(config, state) {
  if (!exhaustive(config))
    return "按需查找。先分析研究问题，需要时再查授权资料中的相关片段，不预先通读全文。引用前独立核对。写稿前逐条比对已有结果和证明思路。";
  if (!bulkReading(config, state))
    return "已配置逐项核查（兼容模式）。现有查找和选定证据继续按需处理，不重跑前置文献核查。";
  return (
    "逐项核查（兼容模式）。预先研读已授权的参考文献、逐项核对候选证据，可能消耗大量步骤和 " +
    (viaCodex(config) ? "Codex 订阅" : "API") +
    " 额度。"
  );
}
export function currentStage(state, config) {
  if (state.stage === "prior_review") {
    const claims = Object.values(state.claims || {});
    return "文献溯源 · " + claims.filter(c => c.prior).length + " / " + claims.length;
  }
  if (state.stage === "prior_lookup" || state.stage === "prior_source_review") {
    const item = state.prior_lookups?.at(-1);
    if (item?.followup_of) {
      const pages = Object.keys(item.windows || {}).sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
      return [
        state.stage === "prior_lookup" ? "本机跨页续读" : "逐页核实出处",
        item.claim,
        item.source,
        pages.join("、"),
      ].join(" · ");
    }
    if (item) return [label(state.stage), item.claim, item.source, item.query].join(" · ");
  }
  if (state.stage === "write" && state.paper?.part === "body" && state.paper.math) return "撰写摘要与引言";
  if (state.stage === "paper_review" && state.paper?.part === "body") return "数学正文独立审稿";
  if (!exhaustive(config) && state.stage === "collect")
    return config?.public_queries?.length ? "检查资料授权与公开检索" : "检查资料授权";
  if (
    !exhaustive(config) &&
    !state.pending_plan &&
    !state.review_queue?.length &&
    !state.paper &&
    !Object.keys(state.claims || {}).length &&
    ["catalogue", "retrieve", "literature", "source_review"].includes(state.stage)
  )
    return "恢复后转入数学探索，停止旧的前置文献核查";
  if (!bulkReading(config, state) && state.stage === "source_review") {
    const ids = state.review_queue || [];
    return "独立核对选定证据" + (ids.length ? " · " + ids.join("、") : "");
  }
  if (state.stage === "lookup") {
    const next = state.inquiries?.find(row => row.status === "pending");
    if (next) return "定向查找 · " + next.source + " · " + next.query + " · 查找后继续" + label(lookupReturn(next));
  }
  return label(state.stage);
}
export const fmt = n => Number(n || 0).toLocaleString("en-US");
export function fileSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  const mib = bytes >= 1024 * 1024;
  return (bytes / (mib ? 1024 * 1024 : 1024)).toFixed(1) + (mib ? " MiB" : " KiB");
}
export function money(value) {
  return "$" + Number(value || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 9 });
}
export function priceTier(tier) {
  return tier === "short" ? "短档" : tier === "long" ? "长档" : tier === "flat" ? "统一单价" : "待确认";
}
export function time(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (isNaN(date.getTime())) return e(iso);
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}
export function badge(value, custom = "") {
  const good = [
    "ok",
    "accepted",
    "reviewed",
    "verified",
    "clear",
    "running",
    "viable",
    "full_text",
    "covered",
    "inflight",
  ];
  const bad = ["gap", "error", "rejected", "conflict", "refuted", "failed", "revise", "disputed", "scope"];
  const muted = ["pending", "conjecture", "local", "interrupted", "unverified"];
  const kind = good.includes(value) ? "good" : bad.includes(value) ? "bad" : muted.includes(value) ? "muted" : "wait";
  return `<span class="badge ${kind}">${e(custom || label(value))}</span>`;
}
export function action(id, text, glyph = "", kind = "", key = "", disabled = false) {
  return `<button type="button" data-action="${e(id)}" data-id="${e(key)}" class="${kind}"${disabled ? " disabled" : ""}>${icon(glyph)}${e(text)}</button>`;
}
export function iconButton(id, title, glyph, key = "") {
  return `<button type="button" class="bare icon-btn" title="${e(title)}" aria-label="${e(title)}" data-action="${e(id)}" data-id="${e(key)}">${icon(glyph)}</button>`;
}
export function link(href, text, glyph = "", kind = "") {
  return `<a class="btn ${kind}" href="${e(href)}">${icon(glyph)}${e(text)}</a>`;
}
export function submit(text, glyph = "done", disabled = false) {
  return `<button type="submit" class="solid"${disabled ? " disabled" : ""}>${icon(glyph)}${e(text)}</button>`;
}
export function head(title, note = "", extra = "") {
  return `<div class="row-head"><div><h2>${e(title)}</h2>${note ? `<p class="sub">${e(note)}</p>` : ""}</div>${extra}</div>`;
}
export function line(title, value, mono = false) {
  return `<div class="pair"><span>${e(title)}</span><span class="${mono ? "mono" : ""}">${e(value ?? "—")}</span></div>`;
}
export function textBox(labelText, value) {
  return value ? `<div class="text-block"><h4>${e(labelText)}</h4><div class="prose">${e(value)}</div></div>` : "";
}
export function details(title, html, open = false) {
  return `<details ${open ? "open" : ""}><summary>${e(title)}</summary><div class="details-content">${html}</div></details>`;
}
export function raw(value, title = "查看结构化记录") {
  return details(title, `<pre>${e(JSON.stringify(value, null, 2))}</pre>`);
}
export function empty(title, hint, glyph, extra = "") {
  return `<div class="empty">${icon(glyph)}<h3>${e(title)}</h3><p>${e(hint)}</p>${extra}</div>`;
}
export function callout(text, kind = "info", extra = "") {
  return `<div class="callout ${kind}">${icon(kind === "warning" ? "alert" : "info")}<div>${e(text)}${extra}</div></div>`;
}
export function field(name, title, value = "", opts = {}) {
  const props = `name="${e(name)}" ${opts.required ? "required" : ""} ${opts.readonly ? "readonly" : ""} placeholder="${e(opts.placeholder || "")}" ${opts.attrs || ""}`;
  const control = opts.rows
    ? `<textarea ${props} rows="${opts.rows}">${e(value)}</textarea>`
    : `<input type="${opts.type || "text"}" ${props} value="${e(value)}">`;
  return `<label class="field ${opts.wide ? "wide" : ""}"><span>${e(title)}${opts.required ? '<b aria-hidden="true"> *</b>' : ""}</span>${control}${opts.hint ? `<small>${e(opts.hint)}</small>` : ""}</label>`;
}
export function check(name, title, checked = false, hint = "", required = false) {
  return `<label class="check"><input type="checkbox" name="${e(name)}" ${checked ? "checked" : ""} ${required ? "required" : ""}><span>${e(title)}${hint ? `<small>${e(hint)}</small>` : ""}</span></label>`;
}
export const num = (min = 0, max = 1e12) => ({ type: "number", attrs: `min="${min}" max="${max}" step="1"` });
export function stageLink(model, tab, text, kind = "", glyph = "", setup = false) {
  return link(`#${model.id}/${tab}${setup ? "/setup" : ""}`, text, glyph, kind);
}
export function fileUrl(m, group, name, rev = m.status.revision) {
  return `/api/research/${encodeURIComponent(m.id)}/artifact/${Number(rev)}/${group}/${encodeURIComponent(name)}`;
}
export function blocked(m) {
  return m.activity.active || !m.stamp || m.engine !== m.state.engine;
}
export function dialog(title, contents, footer = "", form = "") {
  return `<div class="dialog-head"><h2 id="panel-title">${e(title)}</h2>${iconButton("dismiss", "关闭", "close")}</div>
    ${form ? `<form data-form="${form}" autocomplete="off">` : ""}
    <div class="dialog-body">${contents}</div>
    ${footer ? `<div class="dialog-foot">${action("dismiss", "取消", "", "bare")}${footer}</div>` : ""}
    ${form ? "</form>" : ""}`;
}
