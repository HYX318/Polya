import { escaped as h } from "../shared/source.js";
import { renderManuscript } from "../shared/reader.js";

export const searchStatus = status =>
  ({
    queued: "等待检索",
    running: "正在检索",
    disabled: "未开启",
    searched: "已检索",
    partial: "部分完成",
    unavailable: "不可用",
    failed: "失败",
  })[status] ||
  status ||
  "无记录";

const accessLabels = { full_text: "已取得全文", abstract: "仅摘要", unavailable: "原文未核实" };
const relations = {
  direct: "可直接引用",
  adapt: "可调整后引用",
  related: "相关",
  no_match: "未匹配",
  unverified: "待核实",
};

function sourceCard(source, options, applicability) {
  let link = "";
  try {
    const url = new URL(source.url);
    if (["https:", "http:"].includes(url.protocol))
      link = '<a href="' + h(url.href) + '" target="_blank" rel="noopener noreferrer">查看来源 ↗</a>';
  } catch {}
  const status = [
    accessLabels[source.access] || source.access,
    applicability ? relations[source.relation] || source.relation : "",
    source.version,
    source.date,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    '<article class="result-card"><b>' +
    h(source.title || source.url || "来源") +
    "</b>" +
    (source.locator ? "<p>" + h(source.locator) + "</p>" : "") +
    '<p class="compact">' +
    h(status) +
    "</p>" +
    (source.mapping ? renderManuscript(source.mapping, options) : "") +
    (source.excerpt ? "<blockquote>" + h(source.excerpt) + "</blockquote>" : "") +
    link +
    "</article>"
  );
}

function citationItem(citation) {
  const authors = Array.isArray(citation.authors) ? citation.authors.join("、") : citation.authors;
  const detail = [
    authors,
    citation.year,
    citation.doi && "DOI " + citation.doi,
    citation.arxiv && "arXiv " + citation.arxiv,
  ]
    .filter(Boolean)
    .join(" · ");
  const locators = (citation.locators || []).join("、");
  return "<li>" + [citation.title, detail, locators].filter(Boolean).map(h).join(" · ") + "</li>";
}

function listed(title, values) {
  return values.length
    ? "<h4>" + title + "</h4><ul>" + values.map(v => "<li>" + h(v) + "</li>").join("") + "</ul>"
    : "";
}

/** @param {import("../../contracts").ReviewTask} task */
export function literatureEvidence(task, options = {}) {
  const search = task.search;
  const record = task.records.search?.at(-1);
  // Some older reports kept search sources only in the role record.
  const found = search.sources ?? record?.sources ?? [];
  const citations = search.citations || [];
  const queries = search.queries || [];
  const reason = search.reason || task.errors.search;
  const summary = search.summary || record?.summary;
  const reused = task.events?.some(e => e.role === "search" && e.phase === "reused");
  const online =
    '<section data-evidence="search"><h3>公开检索 · ' +
    h(searchStatus(search.status)) +
    "</h3>" +
    (reused ? '<p class="small">复用了同一选区当日的检索记录。</p>' : "") +
    (citations.length
      ? "<h4>提交检索的引文</h4><ul>" + citations.map(citationItem).join("") + "</ul>"
      : queries.length
        ? '<p class="small">本次记录未列出具体引文。</p>'
        : "") +
    listed("实际查询", queries) +
    (!queries.length && ["partial", "searched", "unavailable", "failed"].includes(search.status)
      ? '<p class="small">没有记录实际查询词。</p>'
      : "") +
    (reason ? "<p>" + h(reason) + "</p>" : "") +
    (summary && summary !== reason ? renderManuscript(summary, options) : "") +
    (found.length ? "<h4>检索来源</h4>" + found.map(s => sourceCard(s, options, false)).join("") : "") +
    listed("尚未核实的引文或定位", search.unverified || []) +
    "</section>";

  const assessment = task.records.literature?.at(-1);
  const error = task.errors.literature;
  let label = "";
  if (error) label = "未完成";
  else if (assessment) label = "已完成";
  else if (
    ["queued", "running", "revising", "waiting_author"].includes(task.status) &&
    !task.review_of &&
    ["literature", "joint"].includes(task.mode)
  ) {
    label = task.events?.some(e => e.role === "literature" && e.phase === "running") ? "进行中" : "待开始";
  }
  if (!label && !task.sources.length) return online;
  return (
    online +
    '<section data-evidence="literature"><h3>文献适用性' +
    (label ? " · " + label : "") +
    "</h3>" +
    (error ? '<p class="error">' + h(error) + "</p>" : "") +
    (assessment?.summary ? renderManuscript(assessment.summary, options) : "") +
    task.sources.map(s => sourceCard(s, options, true)).join("") +
    "</section>"
  );
}
