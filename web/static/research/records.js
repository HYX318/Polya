import {
  esc as e,
  action,
  icon,
  badge,
  label,
  details,
  raw,
  fileUrl,
  head,
  blocked,
  line,
  time,
  textBox,
  stageLink,
  empty,
  callout,
  fileSize,
  sourceName,
  purposeOf,
  sourcePurpose,
  exhaustive,
  bulkReading,
  readingPolicy,
  lookupReturn,
  fmt,
  viaCodex,
} from "./ui.js";
import { renderManuscript } from "../shared/reader.js";
import { priorPanel, attributionDetails } from "./provenance.js";

function publicLink(url) {
  if (!/^https:\/\/[^\s\\<>"']+$/i.test(url)) return "";
  return `<a class="outside" target="_blank" rel="noopener noreferrer" href="${e(url)}">${e(url)} ↗</a>`;
}
function localFile(m, group, name, title, download = false, rev = m.status.revision) {
  const url = fileUrl(m, group, name, rev);
  return `<a class="btn small-button" href="${e(url)}" ${download ? `download="${e(name)}"` : 'target="_blank" rel="noopener noreferrer"'}>${icon(download ? "download" : "brief")}${e(title)}</a>`;
}
function call(id, title = "调用") {
  return id ? action("call", title + " #" + id, "", "bare", id) : "";
}

// A reading proposes a use. Only the stored status describes verification,
// and the independent reviewer can disagree with that proposed use.
const evidenceStatuses = {
  unverified: "未核实",
  verified: "已核实",
  disputed: "核对有疑点",
  rejected: "定位失败",
  unknown: "未知",
};
const relations = {
  direct: "可直接引用",
  bridge: "需桥接论证",
  method: "仅借用方法",
  related: "仅作对照，不作推导依据",
  unverified: "尚未判定",
  unknown: "尚未判定",
  unrelated: "不适用",
};
function fieldText(names, value) {
  if (value == null || value === "") return "未记录";
  if (typeof value !== "string") return "未识别";
  return Object.hasOwn(names, value) ? names[value] : `未识别（${value}）`;
}
function evidenceFields({ status, relation, proposed_relation, review }, model = false) {
  const known = typeof status === "string" && Object.hasOwn(evidenceStatuses, status);
  const proposed = status !== "verified" && ["direct", "bridge", "method", "related", "unrelated"].includes(relation);
  const use = (proposed ? "初判 · " : "") + fieldText(relations, relation);
  const definition = !model && status === "verified" && ["confirmed", "continued"].includes(review?.definition);
  return `<dl class="evidence-fields">
    <div><dt>核实状态</dt><dd>${badge(known ? status : "unverified", fieldText(evidenceStatuses, status))}</dd></div>
    ${proposed_relation ? `<div><dt>研读初判</dt><dd>${e(fieldText(relations, proposed_relation))}</dd></div>` : ""}
    <div><dt>${model ? "原记录的适用关系" : "适用关系"}</dt><dd><span class="badge relation">${e(use)}</span></dd></div>
    ${definition ? "<div><dt>核实用途</dt><dd>仅供定义署引，不能作为证明前提</dd></div>" : ""}
    ${model ? '<div><dt>当前用途</dt><dd><span class="badge wait">模型参考 · 不可引用</span></dd></div>' : ""}
  </dl>`;
}

// Checkpoints serialize keys lexically. Sort only the view, keeping the
// original lookup key and the relative order of ties and legacy names.
const evidenceNumbers = new Intl.Collator("en", { numeric: true });
function evidenceForDisplay(records) {
  return Object.entries(records)
    .map(([key, item]) => {
      const id = item.id || key;
      return { key, item, id, numbered: /^E\d+$/.test(id) };
    })
    .sort((a, b) => {
      if (a.numbered !== b.numbered) return a.numbered ? -1 : 1;
      return a.numbered ? evidenceNumbers.compare(a.id, b.id) : 0;
    });
}

function evidence({ key, item, id }, m) {
  const v = item.review;
  return `<article class="evidence" id="evidence-${e(id)}">
    <div class="row-head"><h3>${e(id)} · ${e(item.source)} · ${e(item.page)} · ${e(item.locator)}</h3>
    ${evidenceFields(item, purposeOf(m.state.sources[item.source], m) === "model")}</div>
    ${item.status === "rejected" ? callout("当次定位检查未通过。以下候选引文不能用于证明。", "warning") : ""}
    <blockquote>${e(item.quote)}</blockquote>
    ${textBox("核对说明", v?.reason || item.reason)}
    ${
      v
        ? line("独立核对的适用关系", fieldText(relations, v.relation)) +
          line("书目身份", v.identity === "match" ? "匹配" : "未确认") +
          textBox("原文假设", v.hypotheses) +
          textBox("原文结论", v.conclusion) +
          textBox("关键证明步骤", v.proof_steps) +
          textBox("适用性与桥接", v.mapping)
        : ""
    }
    <div class="buttons">${action("evidence", "定位原文", "sources", "small-button", key)}
      ${call(item.reading_call, "原文分析")}${call(item.review_call, "独立核对")}</div>
    ${raw(item, "定位、书目核验与原文校验值")}
    </article>`;
}
export function evidencePagesPath(m, key) {
  const item = m.state.evidence[key];
  const base = "pages/" + m.status.revision + "/" + encodeURIComponent(item.source);
  return item.status === "rejected" ? base + "/" + encodeURIComponent(key) : base;
}
export function excerptView(m, key, pages, diagnostic = undefined) {
  const item = m.state.evidence[key],
    doc = m.state.sources[item.source],
    page = pages[item.page];
  const digest = doc.files?.[doc.original];
  const canLocate = typeof page === "string" && typeof item.quote === "string" && item.quote.trim();
  const index = canLocate ? page.indexOf(item.quote) : -1;
  const rejected = item.status === "rejected";
  // A read-only diagnostic can supply a missing checksum on a rejected
  // checkpoint, but it cannot override a conflicting recorded checksum.
  const confirmed = diagnostic?.matched === true && diagnostic.original_sha256 === digest;
  const recorded = item.original_sha256 === digest || (rejected && !Object.hasOwn(item, "original_sha256"));
  const match =
    index >= 0 &&
    page.indexOf(item.quote, index + 1) < 0 &&
    typeof digest === "string" &&
    digest.trim() &&
    recorded &&
    (confirmed || (!rejected && diagnostic === undefined));
  const review = rejected
    ? `<h3>本次只读复查</h3>
    ${callout(diagnostic?.message || (match ? "本次复查已定位引文。" : "未取得匹配的复查结果。"), match ? "info" : "warning")}
    <p class="sub">复查仅供查看，不改变历史核实状态。这条候选引文仍不能用于证明。</p>`
    : "";
  const failure =
    rejected && diagnostic?.matched !== true
      ? ""
      : callout("无法唯一定位引文或核对原件校验值，请检查原文版本和页码。", "warning");
  return `${rejected ? "<h3>历史记录</h3>" : ""}${evidenceFields(item, purposeOf(doc, m) === "model")}
    ${line("原文", sourceName(doc))}${line("页与定位", [item.page, item.locator].filter(Boolean).join(" · "))}
    ${line("原件 SHA-256", digest, true)}
    ${review}
    ${match && !rejected ? '<p class="sub">高亮仅表示在该版本的指定页找到了这段引文，定位操作不改变核实状态。</p>' : ""}
    ${match ? `<pre class="excerpt" tabindex="0">${e(page.slice(0, index))}<mark>${e(item.quote)}</mark>${e(page.slice(index + item.quote.length))}</pre>` : failure}
    ${localFile(m, "source", item.source, "打开原始文件")}`;
}
function downloadRef(m, index, showName = false) {
  const filename = m.state.refs[index].name;
  return `<a class="btn small-button" href="${e(fileUrl(m, "ref", index))}" download="${e(filename)}"
    title="${e(filename)}">${icon("download")}${showName ? e(filename) : "下载副本"}</a>`;
}
function sourceCard(m, doc, refIndices) {
  const selected = m.state.catalogue?.selected.includes(doc.id);
  const purpose = purposeOf(doc, m),
    model = purpose === "model";
  const receipt = doc.metadata_receipt;
  const reading = [...m.state.literature]
    .reverse()
    .find(item => item.bibliography && (item.source === doc.id || item.part === doc.id + ".1"))?.bibliography;
  const manuscript =
    doc.original &&
    doc.origin === "local" &&
    !doc.year &&
    (doc.kind === "local_manuscript" || reading?.fields?.kind === "local_manuscript");
  const checked = manuscript && doc.kind === "local_manuscript" && receipt?.review_call;
  const info = [
    doc.authors,
    doc.year,
    receipt?.version_source === "local_digest" ? "版本按本机副本标识" : doc.version,
  ].filter(Boolean);
  if (model) info.push("仅按需查阅模型和定义");
  else if (manuscript)
    info.push(checked ? "本地手稿" : "本地手稿候选", "年份未注明", checked ? "书目已独立核对" : "书目待独立核对");
  else if (doc.original && (!doc.title || info.length < 3))
    info.push(reading?.error || (bulkReading(m.config, m.state) ? "书目待核对" : "书目待核对（仅在需要引用时）"));
  if (doc.title && doc.filename) info.unshift(doc.filename);
  return `<article class="document-row">
    <div class="row-head"><div><div class="meta">${e(doc.id)} · ${e(label(doc.origin))} · ${sourcePurpose(purpose)}${doc.required ? " · 启动需原文授权" : ""}${selected ? " · 已选" : ""}</div>
      <h3>${e(sourceName(doc))}</h3><p class="sub">${e(info.join(" · "))}</p></div>
      <div class="buttons">${badge(doc.access)}${badge(doc.allow_api ? "verified" : "pending", doc.allow_api ? (doc.original ? (viaCodex(m.config) ? "Codex 可读" : "API 可读") : "可发书目") : "仅本机")}</div></div>
    ${doc.doi ? line("DOI", doc.doi, true) : ""}${publicLink(doc.url)}
    ${doc.access_error ? callout(doc.access_error, "warning") : ""}
    ${!doc.original && (doc.required || selected) ? callout("缺少原文。请通过机构或公开渠道获取，再补充文件。", "warning") : ""}
    <div class="buttons">
      ${doc.original ? localFile(m, "source", doc.id, "打开原文") + action("pages", "逐页文本", "", "small-button", doc.id) : ""}
      ${refIndices.length === 1 ? downloadRef(m, refIndices[0]) : ""}
      ${action("source", doc.original ? "编辑与授权" : "补充文件或授权", "edit", "small-button", doc.id, blocked(m))}
      ${action("remove-source", "移除", "", "bare", doc.id, blocked(m))}</div>
    ${
      refIndices.length > 1
        ? details(
            "相同内容的本机副本 · " + refIndices.length,
            `<div class="buttons">${refIndices.map(i => downloadRef(m, i, true)).join("")}</div>`
          )
        : ""
    }
    ${
      doc.original
        ? details(
            "原文版本",
            line("本机副本", doc.original, true) +
              line("SHA-256", doc.files[doc.original], true) +
              (receipt
                ? `<div class="buttons">${call(receipt.reading_call, "提取书目")}${call(receipt.review_call, "独立核对")}</div>`
                : manuscript
                  ? call(reading?.reading_call, "提取书目")
                  : "")
          )
        : ""
    }
    </article>`;
}
function refCard(m, registered) {
  const rows = [];
  for (const [index, ref] of (m.state.refs || []).entries()) {
    if (registered.has(index)) continue;
    const readable = /\.pdf$/i.test(ref.name) || (/\.(md|txt|tex)$/i.test(ref.name) && ref.size <= 1024 * 1024);
    const register = readable
      ? action("source-ref", ref.error ? "重新提取" : "加入资料", "plus", "small-button", index, blocked(m))
      : "";
    rows.push(`<li>${icon("brief")}<bdi>${e(ref.name)} <small>${fileSize(ref.size)}</small>
      ${ref.error ? `<br><span class="sub">${e(ref.error)}</span>` : ""}</bdi>
      <div class="buttons">${downloadRef(m, index)}${register}</div></li>`);
  }
  if (!rows.length) return "";
  return `<section class="card">${head("本机参考文件 · " + rows.length, "这些文件保存在 ref/，未加入研究资料。可提取文字的原文可直接加入。")}
    <ul class="ref-list">${rows.join("")}</ul></section>`;
}
function inquiryHistory(rows, recalls = []) {
  if (!rows?.length) return "";
  const states = { pending: "待查找", found: "找到片段", missing: "未找到", unavailable: "资料不可用" };
  const intents = { context: "理解背景", citation: "核查引用" };
  const entries = [...rows].reverse().map((row, i) => {
    const scope = [row.source];
    if (row.purpose === "model" || row.purpose === "reference") scope.push(sourcePurpose(row.purpose));
    scope.push(fieldText(intents, row.intent), fieldText(states, row.status));
    if (Number.isFinite(row.chars)) scope.push(fmt(row.chars) + " 字符");
    scope.push(lookupReturn(row) === "plan" ? "规划时查找" : "探索时查找");
    const recall = recalls.find(r => r.index === rows.length - 1 - i);
    if (recall) scope.push("R" + recall.revision + " 调回历史片段");
    return `<article class="entry"><div class="meta">${e(scope.join(" · "))}</div>
      <h3>${e(row.query)}</h3>${textBox("查找原因", row.reason)}
      ${row.ids?.length ? line("候选证据", row.ids.join("、")) : ""}
      ${row.windows ? raw(row.windows, "片段位置与校验值") : ""}</article>`;
  });
  return `<section class="card">${head("按需查找记录 · " + rows.length, "背景查找仅提供有限的原文片段。命中仅供参考，引用仍需独立核对。")}
    ${entries[0]}${entries.length > 1 ? details("更早的查找 · " + (entries.length - 1), entries.slice(1).join("")) : ""}</section>`;
}
export function sourcesPage(m) {
  const s = m.state,
    docs = Object.values(s.sources),
    items = evidenceForDisplay(s.evidence);
  const add = `<div class="buttons">${action("source-link", "登记链接", "plus", "", "", blocked(m))}
    ${action("source", "上传原文", "upload", "solid", "", blocked(m))}</div>`;
  // Show a registered copy once, keeping its download next to its reading permission.
  const registered = new Set();
  const cards = docs
    .map(doc => {
      const indices = [];
      for (const [index, ref] of (s.refs || []).entries()) {
        if (!registered.has(index) && doc.original && ref.sha256 === doc.files[doc.original]) {
          registered.add(index);
          indices.push(index);
        }
      }
      return sourceCard(m, doc, indices);
    })
    .join("");
  const output = s.searches
    .map(
      r => `<div class="entry"><h3>${e(label(r.provider))} · ${e(r.query)}</h3>
    <small>${time(r.at)}</small><p>${e(r.error || r.ids.join("、") || "未返回书目")}</p>${publicLink(r.url)}</div>`
    )
    .join("");
  const queue = s.review_queue || [];
  return `<section class="card">${head("参考资料", "上传原文无需填写书目。本机文件默认不共享。", add)}
      ${m.engine === s.engine ? callout(readingPolicy(m.config, s), exhaustive(m.config) ? "warning" : "info") : ""}
      ${cards || empty("还没有登记原文", "可先提供问题描述。有必备原件时，请在启动前登记并授权。", "sources")}
    </section>
    ${refCard(m, registered)}
    ${m.setup ? `<div class="save-bar">${stageLink(m, "brief", "核对问题", "bare", "back")}${stageLink(m, "settings", "下一步，模型与预算", "solid", "next", true)}</div>` : ""}
    ${inquiryHistory(s.inquiries, s.context_recalls)}
    <section class="card">${head("文献依据", "候选条数不代表研究进度。适用关系是提出的用途。只有通过书目、原文和适用条件的独立核对，证据才能按该用途参与推导。")}
      ${queue.length ? line("选定待核对", queue.join("、")) : ""}
      ${items.length ? items.map(row => evidence(row, m)).join("") : empty("暂无可核查的引文", "研读原文后，候选证据与独立核对结果会在这里逐项列出。", "brief")}
      ${s.literature.length ? details("阅读范围与分析", s.literature.map(r => textBox(r.part + " · " + r.pages.join("、"), r.summary)).join("")) : ""}</section>
    <section class="card">${head("检索范围", "仅使用你明确授权的公开检索词。", stageLink(m, "settings", "检索设置", "small-button", "settings"))}
      ${output || callout("尚未执行公开检索，不能据此判断新颖性。")}
      ${s.catalogue ? raw(s.catalogue, "书目筛选记录") : ""}
      ${action("rescan", "重新分析来源", "refresh", "", "", blocked(m))}</section>`;
}

// Topological ranks give the graph a stable reading order. Prefixes keep
// evidence, input and claim IDs in separate namespaces even when names match.
export function dependencyLayout(s) {
  const nodes = new Map(),
    edges = [],
    counts = [];
  function add(id, title, type, rank, status = "") {
    const i = counts[rank] || 0;
    counts[rank] = i + 1;
    nodes.set(id, { id, title, type, rank, status, x: 18 + rank * 204, y: 20 + i * 77 });
  }
  const pending = new Set(Object.keys(s.claims));
  for (const c of Object.values(s.claims)) {
    for (const k of [...c.inputs, ...c.cases]) if (!nodes.has("i-" + k)) add("i-" + k, k, "input", 0);
    for (const ref of c.uses)
      if (!nodes.has("e-" + ref.id)) add("e-" + ref.id, ref.id, "evidence", 0, s.evidence[ref.id]?.status);
  }
  while (pending.size) {
    const ready = [...pending].filter(k => s.claims[k].depends_on.every(d => nodes.has("c-" + d)));
    if (!ready.length) return null;
    for (const k of ready) {
      const c = s.claims[k];
      const from = [
        ...[...c.inputs, ...c.cases].map(i => "i-" + i),
        ...c.uses.map(v => "e-" + v.id),
        ...c.depends_on.map(d => "c-" + d),
      ];
      const rank = from.reduce((r, key) => Math.max(r, nodes.get(key).rank + 1), 0);
      add("c-" + k, k, "claim", rank, c.status);
      from.forEach(id => edges.push([nodes.get(id), nodes.get("c-" + k)]));
      pending.delete(k);
    }
  }
  return {
    nodes: [...nodes.values()],
    edges,
    width: Math.max(1, counts.length) * 204,
    height: 32 + Math.max(1, ...counts) * 77,
  };
}
function graphView(s) {
  const g = dependencyLayout(s);
  if (!g) return callout("依赖图缺少节点或存在循环，请核对检查点。", "warning");
  const lines = g.edges
    .map(([a, b]) => {
      const x = a.x + 150,
        y = a.y + 26,
        u = b.x - 4,
        v = b.y + 26;
      return `<path d="M${x} ${y} C${x + 38} ${y},${u - 38} ${v},${u} ${v}" marker-end="url(#end)"/>`;
    })
    .join("");
  const nodes = g.nodes
    .map(n => {
      const name = n.title.length > 16 ? n.title.slice(0, 14) + "…" : n.title;
      const desc =
        n.type === "input" ? "前提或情形" : n.type === "evidence" ? "证据 · " + label(n.status) : label(n.status);
      const klass =
        n.type === "claim" ? (n.status === "reviewed" ? "checked" : n.status === "gap" ? "gap" : "claim") : "aux";
      return `<g class="${klass}" tabindex="0" role="button" aria-label="${e(n.title + " " + desc)}" data-action="${n.type}" data-id="${e(n.title)}" transform="translate(${n.x} ${n.y})">
      <title>${e(n.title + " · " + desc)}</title><rect width="150" height="52" rx="8"/>
      <text x="12" y="21">${e(name)}</text><text x="12" y="39" class="caption">${e(desc)}</text></g>`;
    })
    .join("");
  return `<div class="graph" tabindex="0" aria-label="证明依赖关系，可横向滚动"><svg width="${g.width}" height="${g.height}" xmlns="http://www.w3.org/2000/svg">
    <defs><marker id="end" markerWidth="7" markerHeight="7" refX="5" refY="3" orient="auto"><path d="M0 0L6 3L0 6Z" fill="#82988e"/></marker></defs>
    <g fill="none" stroke="#91a79b" stroke-width="1.4">${lines}</g>${nodes}</svg></div>`;
}

function related(title, ids, kind) {
  return ids?.length
    ? `<div class="buttons"><small>${e(title)}</small>${ids.map(k => action(kind, k, "", "small-button", k)).join("")}</div>`
    : "";
}
export function claimView(m, c) {
  const d = c.candidate;
  const locked = m.state.target === c.id && !!m.state.brief.target_tex;
  const prior = c.prior && m.state.prior_reviews?.find(r => r.call === c.prior.call && r.claim === c.id);
  return `<article class="claim-row" id="claim-${e(c.id)}">
    <div class="row-head"><h3>${e(c.id)} · ${e(label(c.kind))}</h3>${badge(c.status)}</div>
    <div class="math">${renderManuscript(c.statement)}</div>
    ${textBox("用途", c.purpose)}
    ${related("前提", c.inputs, "input")}${related("核查情形", c.cases, "input")}${related("依赖命题", c.depends_on, "claim")}
    ${related(
      "文献依据",
      c.uses.map(r => r.id),
      "evidence"
    )}
    ${d ? `<h4>${d.outcome === "counterexample" ? "反例推导" : "当前推导"}</h4><div class="math">${renderManuscript(d.derivation)}</div>` : ""}
    ${textBox("待处理的问题", d?.issue)}
    ${c.receipt ? line("文献溯源", prior && m.status?.status !== "conflict" ? "已核查结果和思路 · 署引 " + prior.audit.credits.length + " 项" : "尚未核实") : ""}
    ${prior && m.status?.status !== "conflict" ? related("署引依据", [...new Set(prior.audit.credits.map(r => r.id))], "evidence") : ""}
    <div class="buttons">${call(c.proposal_call, "推导")}${call(c.receipt?.call, "独立审稿")}
      ${c.receipt ? stageLink(m, "reviews", "查看溯源", "bare", "reviews") : ""}
      ${!locked ? action("amend", "修改命题陈述", "edit", "small-button", c.id, blocked(m)) : badge("pending", "目标由作者锁定")}</div>
    ${raw(c, "查看命题、原始推导与审稿记录")}</article>`;
}
export function claimsPage(m) {
  const s = m.state,
    claims = Object.values(s.claims),
    x = s.exploration;
  const challenges = [...s.open, ...s.failures];
  const expl = x
    ? [
        textBox("探索判断", x.reason),
        textBox("特例与边界", x.special_cases.join("\n")),
        textBox("反例探索", x.counterexamples.join("\n")),
      ].join("")
    : "";
  const routes = s.routes
    .map(
      r => `<article class="entry"><div class="row-head"><h3>${e(r.id)}${s.route === r.id ? " · 已选" : ""}</h3>${badge(r.status)}</div>
    ${textBox("方法", r.approach)}${textBox("障碍", r.obstacle)}</article>`
    )
    .join("");
  const notation = Object.entries(s.notation || {})
    .map(([k, v]) => line(k, v.meaning))
    .join("");
  return `<section class="card">${head("证明依赖", "箭头从前提指向依赖它的命题。点击节点可查看陈述或原文。", badge(s.goal_status))}
    ${claims.length ? graphView(s) : empty("尚未建立命题图", "探索与路线设计完成后，会列出需要独立核查的命题。", "claims")}
    ${notation ? details("研究中引入的符号", notation) : ""}</section>
    ${
      challenges.length
        ? `<section class="card">${head("缺口、失败与未解决问题")}
      ${[...challenges]
        .reverse()
        .map(f =>
          f.legacy_plan_call
            ? `<div class="entry"><h3>旧规划记录 · R${e(f.legacy_revision)}</h3>
        <p>当时的规划未收到已找到的背景片段。以下为历史判断。</p>
        ${call(f.legacy_plan_call, "旧规划")}${details("查看原记录", textBox("原因", f.reason))}</div>`
            : `<div class="entry"><h3>${e(label(f.stage || f.cause))} ${e(f.affected?.join("、") || "")}</h3>
        ${call(f.plan_call, "规划")}
        ${textBox("原因", f.reason)}${textBox("路线", f.route)}${raw(f, "查看失败记录")}</div>`
        )
        .join("")}</section>`
        : ""
    }
    ${
      s.counterexamples?.length
        ? `<section class="card">${head("反例记录")}
      ${s.counterexamples.map(v => textBox(v.statement, v.derivation)).join("")}</section>`
        : ""
    }
    ${
      claims.length
        ? `<section class="card">${head("命题清单", "修改陈述会使该命题及下游结论重新待证。")}
      ${claims.map(c => claimView(m, c)).join("")}</section>`
        : ""
    }
    <section class="card">${head("探索与候选路线")}${expl || routes ? expl + routes : empty("尚无探索记录", "特例、反例、可行方法与失败原因将在此保留。", "brief")}</section>`;
}

const checks = {
  hypotheses: "假设",
  inference: "推理",
  quantifiers: "量词",
  endpoints: "端点",
  limits: "极限",
  dependencies: "依赖",
  counterexamples: "反例",
  citations: "引用",
  scope: "范围",
  consistency: "一致性",
};
const modelResults = {
  matches: "与作者指定的模型和范围一致",
  supporting_only: "仅适用于辅助引理",
  mismatch: "模型或适用范围不符",
  unclear: "无法确认模型或适用范围",
};
function modelCheck(check, blockedReason) {
  if (!check) return "";
  const basis = typeof check.basis === "string" ? check.basis.trim() : "";
  // A model mismatch may already include the entire basis in the local rejection.
  return (
    line("主模型与适用范围", fieldText(modelResults, check.result)) +
    (basis && typeof blockedReason === "string" && blockedReason.trimEnd().endsWith(basis)
      ? ""
      : textBox("模型核查依据", basis || "未记录"))
  );
}
function presentationReview(report) {
  if (!report) return "";
  const issues = Array.isArray(report.issues) ? report.issues : [];
  return details(
    "论文写作核查" + (issues.length ? " · " + issues.length + " 处待修订" : ""),
    textBox("章节组织", report.headings) +
      textBox("记号与定义", report.notation) +
      textBox("定理陈述", report.statements) +
      textBox("证明行文", report.proofs) +
      issues
        .map(item => `<div class="finding">${line("位置", item.location)}${textBox("修订建议", item.repair)}</div>`)
        .join(""),
    !!issues.length
  );
}
function reviewEntry(row) {
  const a = row.audit;
  const results = Object.entries(a.checks)
    .map(([k, v]) => {
      if (k === "citations" && v !== "issue" && !a.sources?.length)
        return badge("unverified", v === "none" ? "无登记引文" : "旧记录 · 未核查出处");
      return badge(v === "ok" ? "verified" : "gap", (checks[k] || k) + (v === "ok" ? " ✓" : " · 有疑问"));
    })
    .join("");
  const title = row.part === "body" ? "数学正文独立审稿" : e(label(row.role)) + " · " + e(row.id || "全文");
  return `<article class="entry">
    <div class="row-head"><h3>${title}</h3>
      ${
        row.blocked
          ? badge("gap", "本地核查未通过")
          : a.decision === "clear" && a.presentation?.issues?.length
            ? badge("revise", "写作待修订")
            : badge(a.decision)
      }</div>
    <div class="buttons"><small>检查点 R${row.revision}</small>${call(row.call)}</div>
    ${row.blocked ? callout(row.blocked, "warning") : ""}
    ${modelCheck(a.model_check, row.blocked)}
    <div class="check-results">${results}</div>
    ${presentationReview(a.presentation)}
    ${attributionDetails(a.attributions)}
    ${a.findings
      .map(
        f => `<div class="finding"><div class="buttons">${badge(f.kind)}<strong>${e(f.id)} · ${e(f.location)}</strong></div>
       ${textBox("问题", f.reason)}${textBox("修订建议", f.repair)}</div>`
      )
      .join("")}
    ${a.added_hypotheses?.length ? textBox("额外假设", a.added_hypotheses.join("\n")) : ""}
    ${details(
      "逐项核查依据",
      [...a.inspected, ...a.sources, ...a.cases]
        .map(x => textBox(x.id + (x.assessment ? " · " + label(x.assessment) : ""), x.reason))
        .join("")
    )}
    ${raw(row, "完整审稿记录与版本绑定")}</article>`;
}
export function reviewsPage(m) {
  const s = m.state,
    reviewed = Object.values(s.evidence).filter(v => v.review);
  const p = s.paper?.polishing;
  const polishCalls = m.calls.filter(c => ["polish", "polish_review"].includes(c.role));
  return `${priorPanel(s, m.status?.status === "conflict")}<section class="card">${head("独立数学审稿", "每轮使用独立上下文。审稿记录属于当时的版本，不能替代数学证明或作者验收。")}
    ${s.reviews.length ? [...s.reviews].reverse().map(reviewEntry).join("") : empty("还没有数学审稿意见", "每次候选证明和全文复核的检查结果都会保留。", "reviews")}</section>
    <section class="card">${head("文献独立核对", "", stageLink(m, "sources", "打开资料与证据", "small-button", "sources"))}
    ${
      reviewed
        .map(
          v => `<div class="entry">${badge(v.status)} ${e(v.id)} · ${e(v.source)} ${call(v.review_call)}
      ${textBox("理由", v.review.reason)}</div>`
        )
        .join("") || callout("尚无原文核对记录。")
    }</section>
    <section class="card">${head("润色与局部返修", "每次润色、复核和返修均通过原有独立复核流程，正文变更后重新进行全文数学审查。")}
      ${p ? line("当前润色稿改动", p.edits.length + " 处") + raw(p, "查看当前改动与独立复核凭据") : ""}
      ${polishCalls.length ? `<div class="buttons">${polishCalls.map(c => call(c.id, label(c.role))).join("")}</div>` : callout("尚无润色调用。")}
    </section>`;
}

export function paperLinks(m, revision = m.status.revision, group = "paper") {
  return `<div class="buttons">
    ${action("tex", "阅读稿件", "paper", "small-button", revision)}
    ${localFile(m, group, "main.tex", "TeX", true, revision)}
    ${localFile(m, group, "references.bib", "BibTeX", true, revision)}
    ${
      group === "delivery"
        ? localFile(m, group, "main.pdf", "打开 PDF", false, revision) +
          localFile(m, group, "build.log", "编译日志", true, revision)
        : ""
    }</div>`;
}
export function paperPage(m) {
  const s = m.state,
    b = s.build,
    p = s.paper;
  const body = p?.part === "body",
    ready = !body && !!m.status.delivery,
    accepted = ready && m.status.status === "accepted";
  const title = accepted
    ? "作者已验收"
    : s.legacy_delivery
      ? "旧版交付稿"
      : ready
        ? "待作者验收"
        : body
          ? "数学正文候选稿"
          : p?.part === "article"
            ? "完整论文候选稿"
            : p
              ? "候选稿"
              : s.stage === "write"
                ? "数学正文写作"
                : "尚无可交付稿件";
  const stage = s.legacy_delivery
    ? "旧版交付稿保留原文和历史记录。可先补查文献来源，再重新组稿。"
    : ready
      ? "请逐项核对证明与引用，检查编译稿，再决定是否验收。"
      : body
        ? "可先核对模型、记号、定理陈述与证明。正文通过独立审稿后，系统再撰写摘要与引言，并重新审查全文。"
        : p
          ? "仅供作者核对。完成独立审稿、润色复核与编译检查后才能交付。"
          : s.stage === "write"
            ? "先完成数学正文，通过独立审稿后再撰写摘要与引言。"
            : "可先查阅研究依据和未解决问题，或导出阶段性成果。";
  const sections = Array.isArray(p?.sections) ? p.sections.filter(t => typeof t === "string" && t.trim()) : [];
  return `<section class="card">${head(title, accepted ? m.status.reason : stage, action("report", "阶段报告", "report", "small-button"))}
    ${
      p
        ? `${line("稿件版本", label(p.kind) + " · " + p.digest.slice(0, 16), true)}
      ${line(body ? "正文数学审查" : "全文数学审查", p.math ? "已核对当前稿件" : "当前稿件尚未通过复核")}
      ${
        s.legacy_delivery
          ? callout("该版本没有逐条文献溯源记录。", "warning")
          : line(
              "稿件署引",
              p.math?.audit?.attributions?.length
                ? "已逐处核对 " + p.math.audit.attributions.length + " 项"
                : p.math?.audit?.checks?.citations === "none"
                  ? "无登记引文，请查阅逐条溯源理由"
                  : "尚未核实"
            )
      }
      ${body ? "" : line("润色复核", p.polishing ? "已有记录" : "未完成")}
      ${sections.length ? `<div class="paper-sections"><h3>章节目录</h3><ol lang="en">${sections.map(t => `<li>${e(t)}</li>`).join("")}</ol></div>` : ""}
      <div class="buttons">${call(p.author_call, p.part ? "正文写作" : "写作")}${call(p.front_call, "摘要与引言")}${call(p.math?.call, body ? "正文审稿" : "全文审稿")}${stageLink(m, "reviews", "查看审稿", "bare", "reviews")}</div>
      ${paperLinks(m, m.status.revision, ready ? "delivery" : "paper")}
      ${
        ready
          ? `<div class="buttons">${localFile(m, "delivery", "paper.zip", "下载交付包", true)}
        ${!accepted && !s.legacy_delivery ? action("accept", "作者验收", "done", "solid", "", blocked(m)) : ""}</div>`
          : ""
      }
      ${p.math ? action("rewrite", s.legacy_delivery ? "补查文献并重新组稿" : "退回写作阶段", "edit", "bare", "", blocked(m)) : ""}`
        : s.stage === "write"
          ? stageLink(m, "claims", "查看已复核命题", "small-button", "claims")
          : empty(
              "等待有依据的研究结果",
              "系统不会把未核实命题写成已证结论。",
              "paper",
              stageLink(m, "claims", "检查命题与路线", "small-button", "claims")
            )
    }
    </section>
    ${
      b && !body
        ? `<section class="card">${head("编译与排版", "", badge(b.status === "success" ? "verified" : "failed", b.status === "success" ? "编译成功" : "编译未通过"))}
      ${(b.warnings || []).map(t => callout(t, "warning")).join("")}
      ${(b.errors || []).map(err => callout(err.path + " · " + err.line + " · " + err.message, "warning")).join("")}
      ${details("查看编译日志", `<pre>${e(b.log)}</pre>`)}
      ${
        ready
          ? `<div class="previews">${b.pages
              .map(
                pg => `<figure>
       <a target="_blank" rel="noopener noreferrer" href="${fileUrl(m, "page", pg.page)}"><img src="${fileUrl(m, "page", pg.page)}" loading="lazy" alt="编译预览第 ${pg.page} 页"></a>
       <figcaption>第 ${pg.page} 页 · ${pg.words} 词</figcaption></figure>`
              )
              .join("")}</div>`
          : ""
      }
      </section>`
        : ""
    }`;
}
