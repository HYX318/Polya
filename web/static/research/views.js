import {
  esc as e,
  icon,
  iconButton,
  action,
  badge,
  label,
  head,
  link,
  stageLink,
  callout,
  details,
  time,
  line,
  fmt,
  money,
  empty,
  textBox,
  blocked,
  priceTier,
  exhaustive,
  bulkReading,
  readingPolicy,
  currentStage,
  lookupReturn,
  providerName,
  viaCodex,
  subscriptionTimeout,
} from "./ui.js";
import { editPage, settingsPage, steps, sameFields, modelSummary } from "./setup.js";
import { sourcesPage, claimsPage, reviewsPage, paperPage } from "./records.js";

export const tabs = {
  overview: "研究概览",
  brief: "问题与条件",
  sources: "资料与证据",
  claims: "命题与路线",
  reviews: "独立审稿",
  paper: "论文与验收",
  versions: "版本历史",
  usage: "用量与费用",
  settings: "模型与预算",
};

export function barriers(m) {
  const problems = [...m.errors, ...(m.doctor?.model_blockers || [])];
  const c = m.config;
  if (m.status.status === "conflict") problems.push(m.status.reason);
  if (c) {
    if (m.state.stage === "compile" && !c.tools.compile) problems.push("请授权在本机编译候选稿。");
    if (["write", "polish"].includes(m.state.stage) && m.doctor.checks.writing_rules !== "ok")
      problems.push(m.doctor.checks.writing_rules);
    if (
      !c.tools.share_arxiv &&
      Object.values(m.state.sources).some(doc => doc.origin === "arxiv" && doc.allow_api && doc.original)
    )
      problems.push("请重新分析资料或恢复 arXiv 原文授权。");
  }
  return [...new Set(problems.filter(Boolean))];
}
function mainAction(m, overview = false) {
  if (m.activity.active)
    return action(
      "pause",
      m.status.stop ? "正在暂停" : "暂停研究",
      "pause",
      "",
      "",
      !!m.status.stop || m.status.status !== "running"
    );
  if (m.status.status === "conflict" || !m.stamp)
    return overview ? "" : stageLink(m, "overview", "检查冲突", "solid", "alert");
  if (!m.start) {
    if (["awaiting_acceptance", "accepted"].includes(m.status.status))
      return stageLink(m, "paper", "查看交付稿", "solid", "paper");
    if (m.state.stage === "needs_input") {
      if (m.state.open?.at(-1)?.cause === "need_source") return stageLink(m, "sources", "补充资料", "solid", "sources");
      return stageLink(m, "brief", "补充问题", "solid", "edit");
    }
    if (m.status.repair) return stageLink(m, "settings", "核对返修上限", "solid", "settings");
    return action("report", "查看阶段报告", "report", "solid");
  }
  if (barriers(m).length) {
    const missing = Object.values(m.state.sources).some(
      doc => doc.required && (!doc.files || !doc.original || !doc.allow_api)
    );
    if (!overview) return stageLink(m, "overview", "启动前检查", "solid", "reviews");
    return stageLink(
      m,
      missing ? "sources" : "settings",
      missing ? "补充资料与授权" : "检查模型与预算",
      "solid",
      missing ? "sources" : "settings"
    );
  }
  return action("run", m.start === "resume" ? "恢复研究" : "启动研究", "play", "solid");
}

export function toolbar(m) {
  if (!m) return "";
  return `<span class="top-status" title="${e(m.status.reason)}">${badge(m.status.status)}</span>
    ${iconButton("refresh", "刷新本机记录", "refresh")}${action("report", "阶段报告", "report", "report-button")}
    ${mainAction(m)}`;
}
export function desk(m, tab, catalog, menu = undefined) {
  const s = m.state;
  const counts = { sources: m.status.sources, claims: Object.keys(s.claims).length, reviews: s.reviews.length };
  const nav = Object.entries(tabs)
    .map(
      ([key, title], i) =>
        `${[2, 6].includes(i) ? "<hr>" : ""}<a href="#${m.id}/${key}" ${key === tab ? 'aria-current="page"' : ""}>
    ${icon(key)}${title}${counts[key] ? `<span>${counts[key]}</span>` : ""}</a>`
    )
    .join("");
  const contents = {
    overview: () => overview(m, catalog.template),
    brief: () => editPage(m, catalog.template),
    sources: sourcesPage,
    claims: claimsPage,
    reviews: reviewsPage,
    paper: paperPage,
    usage,
    versions,
    settings: () => settingsPage(m, catalog.roles, menu, catalog.standard_prices, catalog.pricing),
  };
  const i = { sources: 1, settings: 2, overview: 3 }[tab];
  return `<div class="layout"><aside>
    ${link("#", "所有课题", "back", "bare")}
    <div class="side-project"><strong title="${e(s.brief.topic)}">${e(s.brief.topic)}</strong>
    <button type="button" data-action="path" title="${e(m.path)}" class="bare folder-name">${icon("folder")}<span>${e(m.path.split("/").pop())}</span></button></div>
    <nav aria-label="课题页面">${nav}</nav>
    <div class="side-bottom"><small>${providerName(m.config)}</small>
    <button type="button" data-action="path" class="bare">本机目录与终端命令 ${icon("next")}</button></div></aside>
    <main id="content" class="workspace">
      <div class="crumb">${link("#", "课题", "", "bare")}<span>/</span><button data-action="path" class="bare path-label">${e(s.brief.topic)}</button><span>R${m.status.revision}</span></div>
      <div class="row-head heading"><h1 tabindex="-1">${tabs[tab]}</h1>${badge(m.status.status)}</div>
      ${m.setup && i !== undefined ? steps(i) : ""}
      <div id="stale" hidden>${callout("本机记录有更新。为保留当前输入，页面暂未刷新。", "warning", action("refresh", "重新载入", "refresh", "small-button"))}</div>
      ${issues(m, tab)}
      ${contents[tab](m)}
    </main></div>`;
}

export function upgradeNotice(s) {
  const keep = "升级会保留旧引擎、检查点和费用记录。";
  if (s.delivery || s.stage === "awaiting_acceptance") return keep + "已交付的论文不会自动重写。";
  if (
    s.goal_status === "reviewed" &&
    Object.values(s.claims || {}).some(c => !c.prior) &&
    ["write", "paper_review", "polish", "compile"].includes(s.stage)
  )
    return keep + "已复核的推导和旧稿继续保留。恢复后会逐条核查已有结果与证明思路，再按署引要求重新组稿。";
  if (s.paper && !s.paper.part && ["write", "paper_review", "polish", "compile"].includes(s.stage))
    return (
      keep + "已复核的命题继续保留，旧稿可从版本历史查看。恢复研究后将重新组织数学正文，通过独立审稿后再写摘要与引言。"
    );
  if (s.paper?.part && ["paper_review", "polish", "compile"].includes(s.stage))
    return keep + "如需更新旧排版模板，会另存候选稿，保留正文和参考文献。恢复后独立审查当前版本。";
  const last = s.open?.at(-1);
  if (s.stage === "needs_input" && last?.stage === "prior_review" && last.cause === "need_source")
    return keep + "系统会检查是否漏读了已授权的相邻页。符合条件时保留原审稿记录，等你恢复研究后再核对跨页原文。";
  const interruptedPlan =
    s.stage === "partial" &&
    last?.stage === "plan" &&
    last.cause === "open" &&
    !s.repair &&
    !s.paper &&
    !s.pending_plan &&
    !Object.keys(s.claims).length &&
    s.inquiries?.some(row => row.status === "found" && row.intent === "context" && row.purpose === "reference");
  const notice = interruptedPlan
    ? "升级会检查能否复用已找到的参考片段。若检查通过，课题将暂停在路线设计阶段，等你确认恢复研究。"
    : "按需模式会停止旧的前置文献核查队列。";
  return notice + keep;
}
function issues(m, tab) {
  const items = m.errors.map(msg => callout(msg, "warning"));
  if (m.engine !== m.state.engine) {
    items.push(
      callout(
        "此课题固定在旧引擎版本。升级前会运行本地回归测试。" + upgradeNotice(m.state),
        "warning",
        action("upgrade", "测试并升级", "versions", "small-button", "", m.activity.active || !m.stamp)
      )
    );
  } else if (m.status.status === "conflict") {
    const sync = m.brief && !sameFields(m.brief, m.state.brief);
    items.push(
      callout(
        m.status.reason + " 当前记录仅供对照。",
        "warning",
        sync
          ? stageLink(m, "brief", "核对并同步课题", "small-button")
          : stageLink(m, "versions", "查看历史版本", "small-button")
      )
    );
  } else if (m.activity.active && ["settings", "brief", "sources"].includes(tab)) {
    items.push(callout("当前有进程正在使用此目录。请先暂停，再修改输入或授权。"));
  }
  return items.join("");
}

const researchPhases = [
  ["证明与复核", ["prove", "referee", "prior_review", "prior_lookup", "prior_source_review"]],
  ["写作与审稿", ["write", "paper_review"]],
  ["独立润色", ["polish", "polish_review"]],
  ["编译与验收", ["compile", "awaiting_acceptance"]],
];
function phases(m) {
  // A targeted lookup is an activity within a research phase, not a
  // prerequisite the author must finish before exploring the question.
  const preflight = bulkReading(m.config, m.state) || m.engine !== m.state.engine;
  const phaseGroups = preflight
    ? [
        ["文献核查", ["collect", "catalogue", "retrieve", "literature", "source_review"]],
        ["探索与路线", ["explore", "plan"]],
        ...researchPhases,
      ]
    : [["数学探索", ["explore"]], ["设计路线", ["plan"]], ...researchPhases];
  let stage = m.state.stage;
  if (!preflight && stage === "lookup") {
    stage = lookupReturn(m.state.inquiries?.find(row => row.status === "pending"));
  } else if (!preflight && stage === "source_review") {
    const previous = [...m.history].reverse().find(h => phaseGroups.some(([, keys]) => keys.includes(h.stage)));
    stage = previous?.stage;
  }
  const current = phaseGroups.findIndex(([, keys]) => keys.includes(stage));
  return `<ol class="phase-track">${phaseGroups
    .map(([name, keys], i) => {
      const seen = m.history.some(row => keys.includes(row.stage));
      return `<li class="${i === current ? "current" : seen ? "visited" : ""}" ${i === current ? 'aria-current="step"' : ""}><span>0${i + 1}</span>${name}</li>`;
    })
    .join("")}</ol>`;
}
function budgetBar(title, known, reserved, limit, dollar = false) {
  const display = dollar ? money : fmt;
  const percent = n => (limit > 0 ? Math.min(100, Math.max(0, (Number(n || 0) / Number(limit)) * 100)) : 0);
  return `<div class="budget-bar"><div><strong>${e(title)}</strong><span>${display(known)}${Number(reserved) > 0 ? ` <em>+ ${display(reserved)} 预留</em>` : ""} / ${display(limit)}</span></div>
    <div class="meter" aria-hidden="true"><i style="width:${percent(known)}%"></i><i style="width:${percent(reserved)}%"></i></div></div>`;
}
function budget(m) {
  const u = m.status.usage,
    b = m.status.budget;
  if (!b) return callout("预算设置不可用，请检查 config.json。", "warning");
  const codexCalls = u.codex_calls ?? m.calls?.filter(viaCodex).length ?? 0;
  const dollars = viaCodex(m.config)
    ? line(
        "API 历史估算",
        money(u.estimated_usd) + (Number(u.reserved_usd) ? " + " + money(u.reserved_usd) + " 预留" : "")
      )
    : budgetBar("API 美元估算", u.estimated_usd, u.reserved_usd, b.max_usd, true);
  return (
    dollars +
    (viaCodex(m.config) || codexCalls ? line("订阅调用", fmt(codexCalls) + " 次 · 与 API 共用下方上限") : "") +
    budgetBar("Tokens", u.total_tokens, u.reserved_tokens || 0, b.max_tokens) +
    budgetBar("调用次数", u.calls, 0, b.max_calls) +
    (u.unknown_calls
      ? callout("有 " + u.unknown_calls + " 次调用用量未确认。保守预留计入预算，恢复版本不会清零。", "warning")
      : "")
  );
}
function tools(m) {
  const d = m.doctor;
  if (!d) return "";
  const model = v => (typeof v === "object" ? v.model + " · " + (v.effort || "默认推理") : v);
  return details(
    "检查本机环境与工具",
    line("执行方式", providerName(m.config)) +
      line(
        "凭证",
        d.checks.credentials === "ok"
          ? viaCodex(m.config)
            ? "检测到 Codex CLI，启动时核对 ChatGPT 登录"
            : "已配置，未联网验证"
          : d.checks.credentials
      ) +
      line("研究模型", model(d.checks.write)) +
      line("审稿模型", model(d.checks.referee)) +
      line("写作规则", d.checks.writing_rules === "ok" ? "已找到适用的本机规则" : d.checks.writing_rules) +
      line(
        "已授权",
        Object.keys(d.tools)
          .filter(k => d.tools[k])
          .map(label)
          .join("、") || "暂无工具授权"
      ) +
      line("TeX 引擎", d.available_engines.join("、") || "未找到") +
      line(
        "可用程序",
        Object.keys(d.programs)
          .filter(k => d.programs[k])
          .join("、") || "无"
      ) +
      line("引擎", m.state.engine, true) +
      stageLink(m, "settings", "修改配置", "small-button", "settings")
  );
}
function upcoming(m) {
  const d = m.doctor;
  if (!d || m.state.stage === "compile") return "";
  const list = [];
  if (d.checks.writing_rules !== "ok" && !["write", "polish"].includes(m.state.stage))
    list.push("写作前需要补齐本机规则。" + d.checks.writing_rules);
  if (!d.tools.compile) list.push("尚未授权本机编译。若生成候选稿，流程会在编译前暂停。");
  else {
    const missing = ["pdftotext", "pdftoppm"].filter(k => !d.programs[k]);
    if (!d.available_engines.includes("pdflatex")) missing.push("pdflatex");
    if (missing.length) list.push("生成与检查 PDF 前请安装 " + missing.join("、") + "。");
    if (!d.programs.latexmk || !d.programs.bibtex) list.push("含参考文献的论文还需要 latexmk 和 BibTeX。");
  }
  return list.length ? callout(list.join("\n")) : "";
}
// Count the stage that produced each checkpoint, not the next stage or API
// calls. The event feed is bounded. Never infer a start from a partial feed.
function stepSummary(m) {
  const start = m.events.find(row => row.status === "running");
  if (!start || !Number.isInteger(start.revision) || start.revision >= m.status.revision) return "";
  const first = m.history.findIndex(row => row.revision === start.revision);
  if (first < 0 || m.history.at(-1)?.revision !== m.status.revision) return "";
  const counts = new Map();
  for (let i = first + 1; i < m.history.length; i++) {
    const before = m.history[i - 1],
      after = m.history[i];
    if (after.revision !== before.revision + 1 || after.event !== before.stage + " → " + after.stage) return "";
    counts.set(before.stage, (counts.get(before.stage) || 0) + 1);
  }
  const parts = [...counts].map(
    ([stage, n]) => (stage === "collect" ? "资料检查与检索" : label(stage)) + " " + n + " 步"
  );
  return line("本轮步骤分布", ["R" + start.revision + " → R" + m.status.revision, ...parts].join(" · "));
}
function overview(m, template) {
  const { status: i, state: s } = m;
  const active = m.calls.filter(c => m.activity.active && c.status === "inflight");
  const n = Object.values(s.claims).filter(c => c.status === "reviewed").length;
  const verified = Object.values(s.evidence).filter(r => r.status === "verified").length;
  const problems = barriers(m);
  const last = m.history.at(-1);
  const latest = m.calls.at(-1);
  const current = m.engine === s.engine;
  const needsSetup = !m.activity.active && (m.start || s.stage === "needs_input");
  const showReason = i.reason && i.status !== "conflict" && !(i.status === "needs_input" && s.brief.missing.length);
  const apiCap = i.status === "paused" && i.reason?.includes("max_usd");
  const timeout = subscriptionTimeout(m);
  return `<section class="card project-card">
    <div class="row-head"><h2>${e(s.brief.topic)}</h2>${badge(i.goal_status, "目标 · " + label(i.goal_status))}</div>
    ${line("科研执行方式", providerName(m.config))}
    <h4>问题描述与研究目标</h4>
    <div class="prose goal">${e(s.brief.goal)}</div>
    ${modelSummary(m)}
    ${s.claims[s.target]?.statement ? textBox("当前主命题", s.claims[s.target].statement) : ""}
    ${
      !s.brief.model_tex && template?.model_tex && template.topic === s.brief.topic
        ? callout(
            "本课题尚未锁定主方程。恢复前请核对反应项的时间、空间依赖。升级引擎会保留原研究范围。",
            "warning",
            stageLink(m, "brief", "核对时空周期模型", "small-button", "brief")
          )
        : ""
    }
    ${s.exploration?.question ? line("探索中的问题", s.exploration.question) : ""}
    ${s.exploration?.obstacle ? line("数学难点", s.exploration.obstacle) : ""}
    <button class="path-link bare" data-action="path">${icon("folder")}<span>${e(m.path)}</span>${icon("copy")}</button>
    ${phases(m)}
    <div class="row-head"><div><h3>${e(i.status === "accepted" ? "作者已验收" : current ? currentStage(s, m.config) : label(s.stage))}</h3>
      <small>检查点 R${i.revision} · ${time(last.created)}</small></div>
      <div class="buttons">${stageLink(m, "brief", "问题与条件", "bare", "brief")}${mainAction(m, true)}</div></div>
    ${
      current && s.stage === "write"
        ? `<p class="sub">${
            s.paper?.part === "body" && s.paper.math
              ? "数学正文已通过独立审稿。补齐摘要与引言后将再次审查全文。"
              : "先组织模型、记号、主结果和证明。数学正文通过独立审稿后再撰写摘要与引言。"
          }</p>`
        : current && m.config
          ? exhaustive(m.config)
            ? callout(readingPolicy(m.config, s), "warning")
            : `<p class="sub">${e(readingPolicy(m.config, s))}</p>`
          : ""
    }
    ${stepSummary(m)}
    ${
      latest && !active.length
        ? `<div class="buttons"><small>最近调用</small>
      ${action("call", "#" + latest.id + " · " + label(latest.role) + " · " + latest.subject, "", "bare", latest.id)}
      ${latest.usage ? `<small>${fmt(latest.usage.total_tokens)} tokens</small>` : ""}</div>`
        : ""
    }
    ${
      timeout
        ? callout(
            timeout,
            "warning",
            stageLink(m, "settings", "核对请求超时", "small-button", "settings") +
              (i.reason?.startsWith("Codex CLI 超时") ? details("暂停记录", textBox("当时的提示", i.reason)) : "")
          )
        : ""
    }
    ${
      timeout && i.reason?.startsWith("Codex CLI 超时")
        ? ""
        : showReason && apiCap && viaCodex(m.config)
          ? callout(
              "下次恢复将使用 Codex 订阅，原 API 美元上限仅适用于 API 调用。",
              "info",
              details("上次 API 暂停原因", textBox("账本记录", i.reason))
            )
          : showReason
            ? callout(
                i.reason,
                ["paused", "partial", "interrupted", "refuted"].includes(i.status) ? "warning" : "info",
                apiCap ? stageLink(m, "settings", "调整预算或切换至 Codex 订阅", "small-button", "settings") : ""
              )
            : ""
    }
    ${i.repair ? callout("返修次数已用完。若决定继续，请将返修上限调至至少 " + i.repair.minimum + " 并核对预算。", "warning") : ""}
    ${i.stop && m.activity.active ? callout("已经请求暂停，等待当前调用结束并写入检查点。") : ""}
    ${active.map(c => `<div class="live"><i></i>${e(label(c.role))} · ${e(c.subject)} · ${e(c.model)} <small>${time(c.started)} 开始${c.timeout_seconds ? " · 单次上限 " + fmt(c.timeout_seconds) + " 秒" : ""}</small></div>`).join("")}
    </section>
    ${
      needsSetup
        ? `<section class="card">
      ${head(problems.length ? "启动前检查" : "本机检查已通过", problems.length ? "解决下列项目后，再核对资料范围与预算。" : "尚未验证在线权限。启动前会再次列出本次授权范围。", badge(problems.length ? "needs_input" : "ready", problems.length ? problems.length + " 项待处理" : "可确认启动"))}
      ${problems.length ? `<ul class="todo">${problems.map(t => `<li>${e(t)}</li>`).join("")}</ul>` : ""}
      <div class="buttons">${stageLink(m, "brief", "补充问题", "", "brief")}${stageLink(m, "sources", "资料授权", "", "sources")}${stageLink(m, "settings", "模型与预算", "", "settings")}</div>
      ${upcoming(m)}${tools(m)}</section>`
        : ""
    }
    <div class="summary-grid">${[
      ["sources", "已核实的证据", verified, null],
      ["claims", "已复核的命题", n, Object.keys(s.claims).length],
      ["reviews", "数学审稿记录", s.reviews.length, null],
      ["claims", "未解决问题", s.open.length + s.brief.missing.length, null],
    ]
      .map(
        ([tab, title, count, total]) =>
          `<a href="#${m.id}/${tab}"><span>${title}</span><strong>${count}${total === null ? "" : `<small> / ${total}</small>`}</strong>${icon("next")}</a>`
      )
      .join("")}</div>
    <div class="overview-split"><section class="card">${head("最近活动", "", stageLink(m, "versions", "全部版本", "bare", "versions"))}
      ${events(m.events.slice(0, 6))}</section>
    <section class="card">${head("累计用量", "", stageLink(m, "usage", "查看账本", "bare", "usage"))}${budget(m)}${needsSetup ? "" : tools(m)}</section></div>
    ${
      s.open.length
        ? `<section class="card">${head("未解决的问题")}${s.open
            .map(row =>
              row.cause === "outside_counterexample"
                ? textBox(
                    row.id + " · " + label(row.cause),
                    [s.brief.cases[row.id], row.reason].filter(Boolean).join("\n")
                  )
                : textBox(label(row.stage || row.cause), row.reason)
            )
            .join("")}</section>`
        : ""
    }`;
}
function events(rows) {
  return `<ol class="events">${rows
    .map(
      r => `<li><span>R${r.revision} · ${time(r.created)}</span>
    <div>${e(r.note || label(r.status))}</div></li>`
    )
    .join("")}</ol>`;
}

function rowList(rows, headers) {
  return `<div class="table-scroll"><table><thead><tr>${headers.map(h => `<th>${h}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(row => `<tr>${row.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
}
export function cacheDetails(tokens) {
  if (!tokens) return "";
  const quantity = value => (value == null ? "未记录" : fmt(value) + " tokens");
  const writes =
    tokens.cache_write_tokens == null
      ? "未记录"
      : quantity(tokens.cache_write_tokens) +
        "（30 分钟 " +
        quantity(tokens.cache_write_30m_tokens) +
        "，12 小时 " +
        quantity(tokens.cache_write_12h_tokens) +
        "）";
  return line("缓存命中读取", quantity(tokens.cached_input_tokens)) + line("缓存写入", writes);
}

const chargeItems = [
  ["input", "普通输入"],
  ["cached_input", "缓存命中读取"],
  ["cache_write_30m", "缓存写入 · 30 分钟"],
  ["cache_write_12h", "缓存写入 · 12 小时"],
  ["output", "输出"],
];
// Decimal strings come from the stored quote and the server's exact calculation.
// For older responses only, move the decimal point in a safe integer string.
function fromNano(amount) {
  if (!Number.isSafeInteger(amount) || amount < 0) return null;
  const digits = String(amount).padStart(10, "0");
  return (digits.slice(0, -9) + "." + digits.slice(-9)).replace(/\.?0+$/, "");
}
const exactUsd = value => (value == null ? "未记录" : "$" + e(value));
const recorded = c => c.cost_breakdown?.recorded_usd ?? fromNano(c.cost_nano);
const reserved = c => c.reserved_usd ?? fromNano(c.reserved_nano);
function ledgerAmount(c) {
  if (viaCodex(c)) return "订阅额度";
  const unsettled = c.cost_breakdown?.status === "pending" || (!c.cost_breakdown && c.cost_nano == null);
  const value = unsettled ? "预留 " + exactUsd(reserved(c)) : exactUsd(recorded(c));
  return value + (c.cost_breakdown?.status === "mismatch" ? '<small class="cost-warning">复算不一致</small>' : "");
}

function quoteTable(c) {
  const rates = c.rates;
  if (!rates || rates.input == null) return "";
  const threshold = rates.long_threshold;
  if (Object.keys(rates).some(key => key.startsWith("long_")) && (!Number.isSafeInteger(threshold) || threshold <= 0))
    return "<small>分档阈值缺失或无效，请查看原单价字段。</small>";
  const tiers =
    threshold == null
      ? [["flat", "统一单价"]]
      : [
          ["short", "短档 ≤ " + fmt(threshold)],
          ["long", "长档 > " + fmt(threshold)],
        ];
  const chosen = tier => (tier === c.price_tier ? ' class="charged-tier"' : "");
  const headings = tiers
    .map(([tier, title]) => `<th scope="col"${chosen(tier)}>${e(title)}${tier === c.price_tier ? " · 本次" : ""}</th>`)
    .join("");
  const rows = chargeItems
    .map(([key, title]) => {
      const prices = tiers
        .map(([tier]) => {
          const value = rates[(tier === "long" ? "long_" : "") + key];
          const fallback = value === null && key.startsWith("cache_write") ? "无写入报价" : "未记录";
          return `<td${chosen(tier)}>${value == null ? fallback : exactUsd(value)}</td>`;
        })
        .join("");
      return `<tr><th scope="row">${e(title)}</th>${prices}</tr>`;
    })
    .join("");
  return `<table class="quote-table"><caption>每百万 tokens 单价（美元）</caption>
    <thead><tr><th scope="col">项目</th>${headings}</tr></thead><tbody>${rows}</tbody></table>`;
}

function costBasis(c, items) {
  const u = c.usage,
    limit = c.rates?.long_threshold;
  const total = u?.input_tokens;
  const comparison =
    limit != null && ["short", "long"].includes(c.price_tier)
      ? (c.price_tier === "short" ? " ≤ " : " > ") + fmt(limit)
      : "";
  const tier =
    total != null && c.rates?.input != null && c.price_tier
      ? `<strong>输入共 ${fmt(total)} tokens${comparison}，整次按${priceTier(c.price_tier)}计价。</strong>`
      : "";
  const parts = ["cached_input", "cache_write_30m", "cache_write_12h", "input"].map(key => items.get(key)?.tokens);
  const ordinary =
    total != null && parts.every(v => v != null)
      ? `<p>普通输入 = 总输入 − 缓存命中读取 − 30 分钟写入 − 12 小时写入</p>
    <div class="cost-formula">${fmt(total)} − ${fmt(parts[0])} − ${fmt(parts[1])} − ${fmt(parts[2])} = ${fmt(parts[3])} tokens</div>`
      : cacheDetails(u);
  const reasoning =
    u?.reasoning_tokens != null && u.output_tokens != null
      ? `<small>输出 ${fmt(u.output_tokens)} tokens 已含 ${fmt(u.reasoning_tokens)} 个推理 tokens，不重复计费。</small>`
      : "";
  const combined =
    u?.total_tokens != null && u.output_tokens != null && total != null && u.total_tokens === total + u.output_tokens
      ? `<p>总用量 = ${fmt(total)} 输入 + ${fmt(u.output_tokens)} 输出 = ${fmt(u.total_tokens)} tokens</p>`
      : "";
  return `<div class="cost-basis">${tier}${ordinary}${combined}${reasoning}</div>`;
}
function feeLines(b, items) {
  if (!items.size) return "";
  const rows = chargeItems
    .map(([key, title]) => {
      const item = items.get(key);
      const formula =
        item?.tokens == null
          ? "未记录"
          : item.rate == null
            ? fmt(item.tokens) + " tokens · 无对应单价"
            : `${fmt(item.tokens)} × ${e(item.rate)} ÷ 1,000,000`;
      return `<li><span>${e(title)}</span><code>${formula}</code><strong>${item?.rate != null && item?.usd != null ? "= " : ""}${exactUsd(item?.usd)}</strong></li>`;
    })
    .join("");
  return `<h3>费用明细</h3><small>每项费用（美元）= tokens × 每百万单价 ÷ 1,000,000</small>
    <ul class="cost-lines">${rows}</ul>
    <div class="cost-total"><span>分项合计（未取整）</span><strong>${exactUsd(b.subtotal_usd)}</strong></div>
    <div class="cost-total"><span>复算金额</span><strong>${exactUsd(b.calculated_usd)}</strong></div>
    <small>先合计，再向上取整到 0.000000001 美元。缓存写入单价已含输入成本。</small>`;
}
export function costBreakdown(c) {
  if (viaCodex(c))
    return `<section class="cost-sheet" aria-label="本次订阅用量">
    <div class="cost-summary"><strong>Codex 订阅</strong>
    <p>使用当前 ChatGPT 账户的 Codex 额度，不计入 API 美元费用。账户限额与额外积分以 Codex 显示为准。</p></div>
    ${c.elapsed_seconds != null ? line("调用耗时", fmt(c.elapsed_seconds) + " 秒") : ""}
    ${c.timeout_seconds ? line("当时的请求超时上限", fmt(c.timeout_seconds) + " 秒") : ""}
    ${c.usage ? costBasis(c, new Map()) : callout("用量尚未确认，已预留 " + fmt(c.reserved_tokens) + " tokens。", "warning")}
    </section>`;
  const b = c.cost_breakdown || { status: c.cost_nano == null ? "pending" : "unavailable", basis: "unknown" };
  const pending = b.status === "pending",
    mismatch = b.status === "mismatch",
    verified = b.status === "verified";
  const status = pending ? "尚未结算" : mismatch ? "复算不一致" : verified ? "与记账额一致" : "无法完整复算";
  const items = new Map((b.items || []).map(row => [row.key, row]));
  const derivedWrites = b.derived_rates?.some(key => key.includes("cache_write_"));
  const history = derivedWrites
    ? "旧记录按调用当时的计价规则推导写入单价。30 分钟和 12 小时分别为同档普通输入价的 1.25 倍和 2.5 倍。"
    : "旧记录按调用当时的计价规则推导费用。";
  const basis =
    b.basis === "legacy"
      ? items.size
        ? history
        : "旧记录没有完整的计价快照。"
      : b.basis === "snapshot"
        ? "依据本次调用时保存的单价。"
        : "";
  const warning = verified
    ? ""
    : b.message || (mismatch ? "账本保留原记账额。" : pending ? "用量尚未确认，预留额不等于实际费用。" : "");
  return `<section class="cost-sheet" aria-label="本次调用费用">
    <div class="cost-summary ${mismatch ? "mismatch" : verified ? "verified" : "unsettled"}"${mismatch ? ' role="alert"' : ""}>
      <div class="row-head"><div>${pending ? "预留金额" : "原记账额"}（美元）<strong>${exactUsd(pending ? reserved(c) : recorded(c))}</strong></div>
        <b>${status}</b></div>
      ${warning ? `<p>${e(warning)}</p>` : ""}
      <small>${basis}${pending && c.reserved_tokens != null ? "预留 " + fmt(c.reserved_tokens) + " tokens。" : ""}预留计价档 · ${priceTier(c.reserved_price_tier)}</small>
    </div>
    ${costBasis(c, items)}${feeLines(b, items)}${quoteTable(c)}
    <small>费用为本地估算，实际收费以 OpenAI 账单为准。</small>
  </section>`;
}
export function usage(m) {
  const u = m.status.usage;
  const missingWrites = new Set(m.calls.filter(c => c.usage && c.usage.cache_write_tokens == null).map(c => c.role));
  const writes = (role, value) =>
    value == null ? "未记录" : fmt(value) + (missingWrites.has(role) ? "<small>部分未记录</small>" : "");
  const apiAmount = (v, n) => (v.calls && v.calls === v.codex_calls ? "—" : money(n));
  const byRole = Object.entries(u.by_role).map(([k, v]) => [
    e(label(k)),
    fmt(v.calls),
    fmt(v.input_tokens),
    fmt(v.output_tokens),
    fmt(v.cached_input_tokens),
    writes(k, v.cache_write_tokens),
    fmt(v.reasoning_tokens),
    apiAmount(v, v.estimated_usd),
    apiAmount(v, v.reserved_usd),
  ]);
  const calls = [...m.calls]
    .reverse()
    .map(c => [
      action("call", "#" + c.id, "", "bare", c.id) + `<small>R${c.revision} · ${providerName(c)}</small>`,
      `${e(label(c.role))}<small>${e(c.subject)}</small>`,
      `${e(c.model)}<small>${e(c.effort || "默认")}</small>`,
      time(c.started),
      badge(c.status === "inflight" && !m.activity.active ? "interrupted" : c.status),
      c.usage ? fmt(c.usage.total_tokens) : "预留 " + fmt(c.reserved_tokens),
      viaCodex(c) ? "—" : `${priceTier(c.price_tier)}<small>预留 · ${priceTier(c.reserved_price_tier)}</small>`,
      ledgerAmount(c),
    ]);
  return `<section class="card">${head(
    "工作区总预算",
    "美元仅统计 API 调用，订阅调用与 API 共用次数和 Tokens 上限。",
    stageLink(m, "settings", "调整预算", "small-button", "settings")
  )}${budget(m)}</section>
    <section class="card">${head("角色用量", "输入总数包含缓存读取和写入，输出总数包含推理 tokens。")}
      ${
        byRole.length
          ? rowList(byRole, ["角色", "调用", "输入", "输出", "缓存读取", "缓存写入", "推理", "API 已用", "API 预留"])
          : empty("尚未发起调用", "只有明确确认运行或连通测试后才会产生调用。", "usage")
      }</section>
    ${
      calls.length
        ? `<section class="card">${head("调用账本", "点击编号查看执行方式、模型、用量和结构化返回。")}
      ${rowList(calls, ["编号", "角色", "模型", "发起时间", "状态", "Tokens", "实际计价档", "估算费用"])}</section>`
        : ""
    }`;
}
function versions(m) {
  const h = [...m.history].reverse();
  const pick = (name, title, base) =>
    `<label class="field"><span>${title}</span><select name="${name}">${h
      .map(
        row =>
          `<option value="${row.revision}" ${base === row.revision ? "selected" : ""}>R${row.revision} · ${e(label(row.stage))}</option>`
      )
      .join("")}</select></label>`;
  const rows = h.map(r => [
    `<strong>R${r.revision}</strong><small>${time(r.created)}</small>`,
    e(label(r.stage)),
    e(r.event),
    `<span class="mono" title="${e(r.digest)}">${e(r.digest.slice(0, 10))}</span>`,
    `<div class="buttons">${action("checkpoint", "查看", "", "small-button", r.revision)}
    ${r.revision !== m.status.revision ? action("restore", "从此恢复", "", "small-button", r.revision, blocked(m) || r.engine !== m.engine) : ""}</div>`,
  ]);
  return `<section class="card">${head("比较检查点", "有候选稿的版本比较 TeX 与 Bib，其余版本比较研究记录。")}
    ${
      h.length > 1
        ? `<form data-form="diff" class="diff-form">${pick("first", "从", h[1].revision)}${icon("next")}
       ${pick("second", "到", h[0].revision)}<button type="submit" class="solid">查看差异</button></form>`
        : callout("当前只有初始版本。每次研究推进或同步课题都会增加检查点。")
    }</section>
    <section class="card">${head("全部版本", "恢复会新增检查点，保留后续版本和累计费用。旧引擎版本仅供对照。")}
     ${rowList(rows, ["版本", "阶段", "操作", "摘要", "查看与恢复"])}</section>
    <section class="card">${head("活动日志", "最近 200 条。完整记录随阶段报告导出。")}
     ${events(m.events)}</section>`;
}
export function recordDiff(text) {
  return text
    ? `<pre class="diff">${text
        .split("\n")
        .map(s => `<span class="${s.startsWith("+") ? "add" : s.startsWith("-") ? "del" : ""}">${e(s)}</span>`)
        .join("\n")}</pre>`
    : callout("这两个版本的比较内容相同。");
}
