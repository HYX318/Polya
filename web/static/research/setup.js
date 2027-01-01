// Author-owned inputs. Keep form serialization independent of the network and router.
import {
  esc as e,
  icon,
  iconButton,
  action,
  head,
  line,
  callout,
  dialog,
  details,
  field,
  num,
  check,
  submit,
  link,
  label,
  money,
  fmt,
  time,
  empty,
  blocked,
  fileSize,
  sourceName,
  purposeOf,
  sourcePurpose,
  exhaustive,
  readingPolicy,
  currentStage,
  textBox,
  viaCodex,
  providerName,
  subscriptionTimeout,
} from "./ui.js";
import { modelOptions, modelPickers, readModels, effectiveModels } from "./models.js";

export const groups = {
  assumptions: "已知假设",
  definitions: "定义",
  notation: "符号",
  cases: "必须核查的情形",
  constraints: "研究约束",
  missing: "仍需补充的材料或问题",
};
const mapped = ["assumptions", "definitions", "notation", "cases"];
const required = { required: true };
/** @param {import("../../contracts").ResearchCatalog} catalog */
export function home(catalog) {
  const recents = catalog.recent
    .map(
      r => `<div class="recent-item">
    <a href="#${r.id}/overview">${icon("folder")}<div><strong>${e(r.topic)}</strong>
      <small class="mono">${e(r.path)}</small></div><small>${time(r.opened)}</small></a>
    ${iconButton("forget", "从最近课题中移除", "close", r.id)}</div>`
    )
    .join("");
  return `<main id="content" class="landing">
    <section class="research-invite">
      <div><p class="portal-label">Pólya &nbsp; / &nbsp; Research</p>
      <h1>从问题开始</h1>
      <p>在独立目录中整理资料、探索证明、核查结论。<br>每次研究都由你确认启动，随时可以暂停。</p>
      <div class="portal-actions"><a href="#new">新建课题 ${icon("plus")}</a><a href="#open">打开研究目录</a></div></div>
    </section>
    <section class="recents">${head("最近课题", "这里只显示你在工作台中明确打开过的目录。", action("refresh", "刷新", "refresh", "bare"))}
    ${recents || empty("还没有打开课题", "已有 CLI 工作区时，选择包含 research.sqlite3 的目录即可继续。", "folder")}</section>
    </main>`;
}

export function pathFields(open = false) {
  return `<div class="path-area">${
    !open
      ? `<div class="segmented">
    <label><input type="radio" name="mode" value="child" checked>新建子目录</label>
    <label><input type="radio" name="mode" value="direct">指定工作目录</label></div>`
      : ""
  }
    <div class="path-select">${field("path", open ? "已有课题目录" : "上级目录", "", { ...required, placeholder: "选择目录或输入本机完整路径", attrs: 'spellcheck="false"' })}
    ${action("pick", "选择目录…", "folder")}</div>
    ${
      open
        ? ""
        : `<div data-child>${field("child", "新目录名称", "", { ...required, placeholder: "例如 nonlocal-continuity", attrs: 'maxlength="160"' })}</div>
    <div class="path-preview"><small>课题将保存在</small><output class="mono" id="resolved">请先选择目录</output></div>`
    }</div>`;
}

export function openPage() {
  return `<main id="content" class="landing narrow">${link("#", "全部课题", "back", "bare")}
    <h1>打开研究目录</h1><form data-form="open" class="card" autocomplete="off">
    ${head("选择已有课题", "选择包含 research.sqlite3、brief.json 和 config.json 的目录。")}
    ${pathFields(true)}
    <div class="buttons">${action("directories", "查找这个目录下的课题", "folder", "small-button")}
      <small>仅查看下一层目录名，不读取论文或原文。</small></div>
    <div id="matches" aria-live="polite"></div>
    ${callout("打开已有课题不会启动或恢复研究。")}
    <div class="end-actions">${link("#new", "新建课题", "", "bare")}${submit("打开课题", "folder")}</div></form></main>`;
}

export function member(group, id = "", value = "") {
  const key = mapped.includes(group);
  return `<div class="data-row ${key ? "keyed" : ""}">
    ${key ? field(group + ".id", "ID", id, { ...required, placeholder: "如 H1", attrs: 'pattern="[A-Za-z][A-Za-z0-9_\\-]{0,47}" title="英文字母开头，使用字母、数字、下划线或短横线，最多 48 个字符"' }) : ""}
    ${field(group, groups[group], value, { ...required, rows: 2, placeholder: "填写内容，可使用 LaTeX" })}
    ${iconButton("drop-row", group === "missing" ? "标记已补齐" : "移除这一项", group === "missing" ? "done" : "close")}</div>`;
}
function groupFields(spec, key) {
  const rows = Object.entries(spec[key])
    .map(([id, value]) => member(key, id, value))
    .join("");
  return `<div class="list-edit"><div class="row-head"><h3>${groups[key]}</h3>${action("add-row", "添加", "plus", "small-button", key)}</div>
    <div data-list="${key}">${rows}</div></div>`;
}
function problemFile(keep = false) {
  return `<label class="dropzone" data-drop>
    ${icon("upload")}<span><strong>导入问题文件</strong>，或拖到这里
    <small>在本机提取为可编辑文字。支持 TXT、Markdown、TeX、PDF、课题 JSON。${keep ? "原件会加入上方参考文件，可单独移除。" : ""}</small></span>
    <input class="sr" name="problem" type="file" accept=".txt,.tex,.md,.pdf,.json" aria-label="导入问题文件"></label>`;
}

function referenceFiles() {
  return `<section class="card">${head("参考文件（可选）", "文件复制到 ref/。能提取文字的原文自动加入资料，无需填写书目。下一步可指定模型参考或参考文献，并单独授权读取。")}
    <label class="dropzone" data-drop>
      ${icon("copy")}<span><strong>选择参考文件</strong>，或拖入多个文件
      <small>可从不同文件夹分批添加。同名文件自动编号。最多 64 个，单个 32 MiB，合计 64 MiB。</small></span>
      <input class="sr" name="refs" type="file" multiple aria-label="选择参考文件"></label>
    <div id="pending-refs" aria-live="polite"></div></section>`;
}

// File inputs hide their source directories. Equal names and sizes alone do
// not distinguish copies of the same file from different drafts.
async function duplicate(files, file) {
  let bytes;
  for (const prior of files) {
    if (prior.name !== file.name || prior.size !== file.size) continue;
    bytes ??= new Uint8Array(await file.arrayBuffer());
    const other = new Uint8Array(await prior.arrayBuffer());
    let i = 0;
    while (i < bytes.length && bytes[i] === other[i]) i++;
    if (i === bytes.length) return true;
  }
  return false;
}
export async function mergeRefs(before, added) {
  const files = [...before];
  if (added.length > 64) throw Error("一次最多选择 64 个参考文件。");
  for (const file of added) {
    if (!file.size || file.size > 32 * 1024 * 1024) throw Error(file.name + " 为空或超过 32 MiB。本次选择未添加。");
    if (await duplicate(files, file)) continue;
    files.push(file);
    if (files.length > 64 || files.reduce((n, f) => n + f.size, 0) > 64 * 1024 * 1024)
      throw Error("参考文件最多 64 个，合计不能超过 64 MiB。本次选择未添加。");
  }
  return files;
}

export function pendingRefs(files) {
  if (!files.length) return "";
  return `<div class="row-head"><strong>待复制 · ${files.length} 个文件</strong>
    <small>${fileSize(files.reduce((n, f) => n + f.size, 0))} / 64 MiB</small></div>
    <ul class="ref-list">${files
      .map(
        (f, i) => `<li>${icon("brief")}<bdi>${e(f.name)}</bdi>
      <small>${fileSize(f.size)}</small>${iconButton("drop-ref", "移除 " + f.name, "close", i)}</li>`
      )
      .join("")}</ul>`;
}

// The checkpoint is authoritative for legacy locks. Only the server may
// separate a formula from an existing description, never the form serializer.
export function modelInputIssue(value, checkpoint) {
  const model = value.trim();
  if (!model || model === checkpoint?.model_tex) return "";
  if (model.length > 500) return "主模型片段最多 500 个字符。请将附加条件写入「研究约束」。";
  // Leave detailed TeX parsing to the server. Do not flag named operators as prose.
  const bare = model.replace(/\\(?:operatorname|mathrm|mathit|mathsf|mathbf)\s*\{[a-zA-Z]+\}|\\[a-zA-Z]+/g, "#");
  if (
    /[^\x20-\x7e]|[$%]|\\[()\[\]]|\\(?:begin|end|text\w*|intertext|emph|mbox)\b/.test(model) ||
    /\b(?:consider|suppose|assume|where|satisfies|periodic|such that|let)\b|\b[a-z]{2,}\s+[a-z]{2,}\b/i.test(bare)
  )
    return "主模型片段只填一行 LaTeX 公式，如 f(t,x,u)，请去掉数学分隔符。周期性等文字说明请填入「研究约束」。";
  return "";
}

function legacyLock(m) {
  const raw = m.state.brief.model_tex,
    effective = m.doctor?.checks?.model_tex;
  if (!raw || typeof effective !== "string" || raw === effective || (m.brief && m.brief.model_tex !== raw)) return "";
  return effective
    ? callout(
        "旧版模型锁含文字说明。原文作为研究条件保留，写作时只锁定下列公式。保留原输入即可继续，无需修改课题。",
        "info",
        line("锁定公式", effective, true)
      )
    : callout(
        "旧版模型锁无法明确分离公式。请在「问题与条件」将说明完整移至「研究约束」，只保留公式。更改研究范围需要确认。",
        "warning"
      );
}

export function modelSummary(m) {
  const model = m.state.brief.model_tex;
  return model ? line("锁定的主模型片段", model, true) + legacyLock(m) : "";
}

/** @param {import("../../contracts").ResearchBrief} b */
export function briefFields(b, modelNotice = "") {
  return `<div class="form-section" id="brief-fields">
    ${field("topic", "课题名称", b.topic, { ...required, placeholder: "给问题起一个便于检索的名字" })}
    ${field("goal", "问题描述与研究目标", b.goal, { ...required, rows: 5, placeholder: "说明研究对象、需要判定的命题或要解决的问题。允许反例、附条件结论和未解情况。", hint: "只填写允许在研究时交给 OpenAI 的内容。启动前还会请你确认。" })}
    ${field("model_tex", "锁定的主模型片段（可选）", b.model_tex || "", { placeholder: "例如 f(t,x,u)", attrs: 'spellcheck="false"', hint: "只填一行 LaTeX 公式，最多 500 字符，省略数学分隔符。主模型的周期性和其他文字条件请写在「研究约束」。留空解除锁定。" })}
    ${modelNotice ? `<div data-legacy-lock>${modelNotice}</div>` : ""}
    ${field("background", "已知背景", b.background, { rows: 4, placeholder: "已知理论、模型和已完成的工作。参考文献原文可在「资料与证据」中登记。" })}
    ${groupFields(b, "constraints")}
    ${details(
      "假设、定义、符号与边界情形",
      `<p class="sub">每项使用唯一的英文 ID，供后续追踪证明依赖。</p>
      ${mapped.map(k => groupFields(b, k)).join("")}
      ${field("target_tex", "锁定目标陈述（可选）", b.target_tex, { rows: 3, hint: "只填写定理陈述的 LaTeX 正文。留空时系统可提出候选陈述，目标仍以问题描述为准。" })}`,
      mapped.some(k => Object.keys(b[k]).length > 0) || !!b.target_tex
    )}
    ${details(
      "论文与写作偏好",
      `${check("applied", "应用数学课题", b.applied, "写作时同时加载本机的 applied-math-writing。")}
      ${field("preferences", "写作偏好", b.preferences, { rows: 3, placeholder: "独立英文论文的篇幅、结构、用语等" })}`,
      !!b.preferences
    )}
    <div class="missing-box">${groupFields(b, "missing")}
      <small>只要还有待补项，就不能启动。补充相应内容后，逐项点击勾号移除。</small></div></div>`;
}

export function steps(current) {
  return `<ol class="steps">${["目录与问题", "资料与授权", "模型与预算", "检查并启动"]
    .map(
      (name, i) =>
        `<li class="${i < current ? "done" : ""}" ${i === current ? 'aria-current="step"' : ""}><span>${i < current ? icon("done") : i + 1}</span>${name}</li>`
    )
    .join("")}</ol>`;
}
export function newPage(catalog) {
  return `<main id="content" class="landing wizard">${link("#", "全部课题", "back", "bare")}
    <h1>新建课题</h1>${steps(0)}
    <form data-form="create" autocomplete="off">
      <section class="card">${head("保存位置", "选择你自己的本机目录。已有文件不会被覆盖。")}
        ${pathFields()}</section>
      ${referenceFiles()}
      <section class="card">${head("研究问题", "直接填写或导入问题文件。", catalog.template ? action("template", "使用非局部扩散模板", "brief", "small-button") : "")}
        ${problemFile(true)}${briefFields(catalog.defaults)}</section>
      <div class="save-bar"><small>${icon("lock")}<span id="copy-summary">仅创建本地课题</span>，初始预算为零。</small>
        ${submit("创建课题并查看资料", "next")}</div>
    </form></main>`;
}

// Only an explicit author action can transfer the periodic model into an existing brief.
export function periodicDraft(brief, template) {
  if (
    !template?.model_tex ||
    !template.definitions?.PeriodicModel ||
    !template.cases?.reaction ||
    brief.topic !== template.topic
  )
    return null;
  const cases = { ...brief.cases };
  for (const id of ["reaction", "genuine"]) {
    const required = template.cases[id],
      existing = cases[id] || "";
    if (required && !existing.includes(required)) cases[id] = [existing, required].filter(Boolean).join("\n");
  }
  const added = template.constraints.filter(
    t => /模型参考|自治|时空周期模型/.test(t) && !brief.constraints.includes(t)
  );
  return {
    ...brief,
    model_tex: template.model_tex,
    definitions: { ...brief.definitions, PeriodicModel: template.definitions.PeriodicModel },
    cases,
    constraints: [...brief.constraints, ...added],
  };
}
export function periodicPreview(before, after) {
  const added = after.constraints.slice(before.constraints.length);
  return dialog(
    "预览时空周期修订",
    callout(
      "填入后仍是本地草稿。请核对原目标、背景和假设是否与新模型一致。确认保存后，旧路线、命题与审稿结论不再沿用，历史版本、资料与费用记录保留。",
      "warning"
    ) +
      textBox("原研究目标（保留）", before.goal) +
      (before.model_tex ? line("当前锁定的主模型片段", before.model_tex, true) : "") +
      line("拟锁定的主模型片段", after.model_tex, true) +
      (before.target_tex
        ? textBox("已锁定的目标陈述（保留，请核对是否包含新模型片段）", before.target_tex) +
          (before.target_tex.includes(after.model_tex)
            ? ""
            : callout("原目标陈述缺少新模型片段。填入后请一并修订目标陈述，再保存。", "warning"))
        : "") +
      textBox("当前定义 · PeriodicModel", before.definitions.PeriodicModel) +
      textBox("拟采用的定义 · PeriodicModel", after.definitions.PeriodicModel) +
      textBox("必须核查的情形 · reaction（保留已有要求）", after.cases.reaction) +
      (after.cases.genuine ? textBox("单列真正时空周期情形 · genuine", after.cases.genuine) : "") +
      added.map(t => textBox("追加研究约束", t)).join(""),
    action("apply-model", "填入表单", "brief", "solid")
  );
}
export function editPage(m, template = undefined) {
  if (!m.brief) return callout("请在工作区修复 brief.json 后刷新。", "warning");
  const changed = !sameFields(m.brief, m.state.brief);
  const draft = periodicDraft(m.brief, template);
  return `<form data-form="brief" autocomplete="off"><section class="card">
    ${head(
      "课题设置",
      "保存后自动定位受影响的证明。旧版本与费用记录都会保留。",
      draft && !sameFields(draft, m.brief)
        ? action("preview-model", "预览时空周期修订", "brief", "small-button", "", blocked(m))
        : ""
    )}
    ${
      changed
        ? callout(
            "磁盘上的课题描述已改变。下方显示磁盘版本，请核对后同步。",
            "warning",
            action("compare-brief", "对照检查点", "versions", "small-button")
          )
        : ""
    }
    <fieldset ${blocked(m) ? "disabled" : ""}>${problemFile()}${briefFields(m.brief, legacyLock(m))}</fieldset>
    </section><div class="save-bar"><small>修改目标、模型、范围或约束需要再次确认。</small>
    ${submit("保存并同步", "done", blocked(m))}</div></form>`;
}
export function sameFields(a, b) {
  if (a === b) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  return (
    Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(k => Object.hasOwn(b, k) && sameFields(a[k], b[k]))
  );
}
export function scopeChanged(a, b) {
  return (
    (a.model_tex || "") !== (b.model_tex || "") ||
    ["goal", "topic", "target_tex", "constraints", "cases"].some(k => !sameFields(a[k], b[k]))
  );
}
export const text = (data, k) => String(data.get(k) ?? "").trim();
function putUnique(result, key, value) {
  if (!key || Object.hasOwn(result, key)) throw Error("ID 或模型名为空或重复，请核对表单。");
  Object.defineProperty(result, key, { value, enumerable: true, configurable: true, writable: true });
}
export function readBrief(data, checkpoint = undefined) {
  const result = { applied: data.has("applied") };
  for (const key of ["topic", "goal", "target_tex", "background", "preferences"])
    result[key] = String(data.get(key) ?? "");
  const model = text(data, "model_tex");
  const issue = modelInputIssue(model, checkpoint);
  if (issue) throw Error(issue);
  if (model) result["model_tex"] = model;
  for (const key of Object.keys(groups)) {
    const values = data.getAll(key).map(String);
    if (!mapped.includes(key)) result[key] = values;
    else {
      const ids = data.getAll(key + ".id");
      const entries = {};
      values.forEach((v, i) => putUnique(entries, String(ids[i]).trim(), v));
      result[key] = entries;
    }
  }
  if (!result["topic"].trim() || !result["goal"].trim()) throw Error("请填写课题名称，并输入问题或导入问题文件。");
  return result;
}

const integer = (min, max) => ({ ...num(min, max), required: true });
const decimal = { attrs: 'inputmode="decimal" pattern="[0-9]+(\\.[0-9]{1,9})?" title="请输入非负数，最多九位小数"' };
const flatKeys = ["input", "output", "cached_input"];
const longKeys = ["long_threshold", "long_input", "long_output", "long_cached_input"];
export const priceKeys = [...flatKeys, ...longKeys];
const budgets = ["max_calls", "max_tokens", "max_usd"];
const limits = {
  max_output_tokens: [16, 1000000],
  timeout_seconds: [1, 86400],
  concurrency: [1, 8],
  max_revisions: [0, 50],
  results_per_query: [1, 10],
};
const tools = {
  crossref: ["检索 Crossref 书目", "公开发送下方指定的检索词。"],
  arxiv: ["检索 arXiv 书目", "只检索授权的词组，公开书目可交给模型筛选。"],
  download_arxiv: ["下载所选 arXiv 原文", "将公开 PDF 和逐页文字保存在课题下。需同时授权 arXiv 检索。"],
  share_arxiv: ["允许研究模型阅读下载的 arXiv 原文", "仅发送所需文字与元数据。本机导入的文献仍按逐项授权处理。"],
  compile: ["在本机编译论文", "用本机 TeX 工具生成 PDF 和逐页预览。关闭时研究会停在编译前。"],
};
export function priceRow(model = "", rates = {}, catalog = undefined, standards = {}) {
  const hasTiers = Object.hasOwn(standards, model) && !!standards[model].long_threshold;
  const expanded = (hasTiers && !matchesStandard(rates, standards[model])) || longKeys.some(k => rates[k] != null);
  // Keep the lexical form of CLI decimals, including .20 and 2e-1. The
  // backend validates exact decimal amounts, never a browser floating point.
  const cells = prefix =>
    flatKeys
      .map((k, i) =>
        field(
          "price." + prefix + k,
          (prefix ? "长档" : expanded ? "短档" : "") + ["输入", "输出", "缓存输入"][i],
          rates[prefix + k] ?? "",
          { attrs: 'inputmode="decimal"', placeholder: i < 2 ? "美元" : "可选" }
        )
      )
      .join("");
  return `<div class="data-row prices">
    <label class="field"><span>模型 ID <b aria-hidden="true">*</b></span>
      <select name="price.model" required>${modelOptions(model, "选择模型", catalog, true)}</select></label>
    ${cells("")}${iconButton("drop-row", "移除价格", "close")}
    <details class="long-rates"${expanded ? " open" : ""}><summary>长上下文分档</summary>
      <div>${field("price.long_threshold", "输入阈值（tokens）", rates["long_threshold"] ?? "", { ...num(1, 1e9), placeholder: "正整数" })}
      ${cells("long_")}</div>
      <small>单次输入含缓存读写。等于或低于阈值按上方短档计费，超过阈值整次请求按长档计费。</small>
    </details></div>`;
}

function selectedPrices(c, modelCatalog, standards) {
  const { model, review_model } = effectiveModels(c, modelCatalog);
  return [...new Set([model, review_model])].filter(Boolean).map(id => ({
    id,
    role: id === model && id === review_model ? "研究与写作、独立审稿" : id === model ? "研究与写作" : "独立审稿",
    rates: Object.hasOwn(standards, id) ? standards[id] : null,
  }));
}

// Compare decimal significands and powers exactly. Never round a custom quote
// to Standard or rewrite an old CLI value in config.json.
function decimalKey(value) {
  const match = /^\+?(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(String(value).trim());
  if (!match || (!match[1] && !match[2])) return null;
  const fraction = match[2] || "";
  const digits = (match[1] + fraction).replace(/^0+/, "");
  if (!digits) return "0";
  const sig = digits.replace(/0+$/, "");
  return sig + "e" + (Number(match[3] || 0) - fraction.length + digits.length - sig.length);
}
function matchesStandard(rates, standard) {
  return (
    !!standard &&
    Object.entries(rates).every(
      ([key, value]) => Object.hasOwn(standard, key) && decimalKey(value) === decimalKey(standard[key])
    )
  );
}
function rateLines(rates) {
  const amounts = prefix => {
    const cached = rates[prefix + "cached_input"];
    return [
      money(rates[prefix + "input"]),
      money(rates[prefix + "output"]),
      cached == null ? "按输入价估算" : money(cached),
    ].join(" / ");
  };
  if (!rates.long_threshold) return line("统一单价", amounts(""));
  const threshold = fmt(rates.long_threshold);
  return line("短档 ≤ " + threshold, amounts("")) + line("长档 > " + threshold, amounts("long_"));
}
function cacheWrites(models, pricing) {
  const chargeable = [...new Set(models)].filter(id => pricing?.write_models?.includes(id));
  return chargeable.length
    ? `<small class="cache-note">${e(chargeable.join("、"))} 的缓存写入按对应档输入单价计费。默认 30 分钟为 1.25×，12 小时为 2.5×，以 API 返回的保留时长为准。</small>`
    : "";
}
function pricingSource(pricing) {
  if (!pricing?.checked_on || !/^https:\/\/(?:[\w-]+\.)*openai\.com\//i.test(pricing.url)) return "";
  return `<small><a href="${e(pricing.url)}" target="_blank" rel="noopener noreferrer">OpenAI 官方价格 ↗</a> · ${e(pricing.checked_on)} 核对</small>`;
}
function priceSource(source) {
  return source === "standard" ? "Standard · 自动匹配" : source === "custom" ? "自定义单价" : "价格未核实";
}
export function quoteOrigin(c) {
  if (viaCodex(c)) return "";
  return (
    line("价格来源", c.price_source ? priceSource(c.price_source) : "未记录") +
    (c.price_source === "standard" ? pricingSource({ url: c.price_url, checked_on: c.price_checked_on }) : "")
  );
}
export function priceGuide(c, modelCatalog, standards = {}, pricing = undefined, data = undefined) {
  const rows = selectedPrices(c, modelCatalog, standards);
  if (!rows.length) return `<p class="sub">选择模型后自动匹配已核实的 Standard 价格。</p>`;
  const names = data?.getAll("price.model");
  const cards = rows
    .map(({ id, role, rates }) => {
      const index = names?.indexOf(id) ?? -1;
      const custom = data
        ? index < 0
          ? {}
          : rowRates(data, index)
        : Object.hasOwn(c.prices_per_million || {}, id)
          ? c.prices_per_million[id]
          : {};
      const hasCustom = Object.keys(custom).length > 0;
      const automatic = matchesStandard(custom, rates);
      const error =
        index !== names?.lastIndexOf(id) && index >= 0
          ? "自定义单价重复，请只保留一行。"
          : hasCustom
            ? priceProblem(custom, rates)
            : "";
      const source = automatic ? "standard" : hasCustom ? "custom" : "missing";
      let body;
      if (error) body = callout(error, "warning");
      else if (source === "missing")
        body = `<small class="price-alert">此模型没有已核实的价格。启动前请核对计价方案并添加自定义单价。</small>`;
      else {
        body = rateLines(automatic ? rates : custom);
        if (automatic && hasCustom) body += "<small>已有报价与 Standard 一致，缺项按官网价补齐。</small>";
        if (!automatic && rates) body += "<small>当前使用自定义报价。移除对应行可恢复 Standard 自动计价。</small>";
      }
      return `<div class="rate-sheet"><div class="row-head"><strong>${e(id)}</strong>
      <span class="badge ${error || source === "missing" ? "wait" : automatic ? "good" : "muted"}">${error ? "报价待核对" : priceSource(source)}</span></div>
      <small>${role}</small>${body}</div>`;
    })
    .join("");
  return `<div class="standard-prices"><div class="row-head"><strong>每百万 tokens 单价（美元）</strong>
    ${rows.some(r => r.rates) ? pricingSource(pricing) : ""}</div>
    <small>依次为输入、输出、缓存命中读取。单次输入总量含缓存读写。</small>
    ${cards}${cacheWrites(
      rows.map(r => r.id),
      pricing
    )}</div>`;
}

function rowRates(data, i) {
  const rates = {};
  for (const k of priceKeys) {
    const value = String(data.getAll("price." + k)[i] ?? "").trim();
    if (value) rates[k] = value;
  }
  return rates;
}
function priceProblem(rates, standard) {
  if (!rates.input || !rates.output) return "请填写输入和输出单价，或清空此组单价。";
  if (
    Object.entries(rates).some(
      ([k, v]) => k !== "long_threshold" && (decimalKey(v) === null || !Number.isFinite(Number(v)))
    )
  )
    return "请核对自定义单价。";
  const fixed = standard?.long_threshold;
  if (!longKeys.some(k => rates[k] != null) && (!fixed || matchesStandard(rates, standard))) return "";
  if (!rates.long_threshold || !rates.long_input || !rates.long_output)
    return "请补齐长档输入阈值、输入和输出单价，或清空此组单价。" + (fixed ? "清空后自动使用 Standard。" : "");
  const threshold = Number(rates.long_threshold);
  if (!Number.isSafeInteger(threshold) || threshold < 1 || threshold > 1e9)
    return "输入阈值必须是不超过 10 亿的正整数。";
  if (fixed && threshold !== fixed) return "输入阈值应为 " + fmt(fixed) + " tokens（含缓存）。";
  return "";
}

function readPrices(data, activeStandards) {
  const prices = {};
  data.getAll("price.model").forEach((model, i) => putUnique(prices, String(model).trim(), rowRates(data, i)));
  for (const [model, rates] of Object.entries(prices)) {
    if (!Object.keys(rates).length) {
      delete prices[model];
      continue;
    }
    const error = priceProblem(rates, activeStandards.find(row => row.id === model)?.rates);
    if (error) throw Error(model + " " + error);
    if (rates.long_threshold) rates.long_threshold = Number(rates.long_threshold);
  }
  return prices;
}

function apiOnly(c, html) {
  return `<fieldset data-openai ${viaCodex(c) ? "hidden disabled" : ""}>${html}</fieldset>`;
}
function providerPanel(c) {
  return `${head("科研执行方式", "保存配置后需重新确认启动或恢复，既有检查点和历史用量保留。", `<small>已保存 · ${providerName(c)}</small>`)}
    <div role="radiogroup" aria-label="科研执行方式" class="provider-choices">
      ${[
        ["openai", "OpenAI API", "使用 API 密钥，按 token 估算美元费用"],
        ["codex", "Codex 订阅", "使用本机 Codex 的 ChatGPT 登录"],
      ]
        .map(
          ([key, name, description]) =>
            `<label><input type="radio" name="provider" value="${key}" ${(c.provider || "openai") === key ? "checked" : ""}>
          <span><strong>${name}</strong><small>${description}</small></span></label>`
        )
        .join("")}
    </div>
    <div data-codex ${viaCodex(c) ? "" : "hidden"}>${callout("请在本机运行 codex login 并使用 ChatGPT 登录。订阅限额用尽时暂停，不会切回 API。若已开启额外积分消费，请核对账户设置。")}</div>`;
}
function stageRow(role, c) {
  return `<div class="stage-row"><strong>${e(label(role))}<small>${e(role)}</small></strong>
    ${budgets
      .map((k, i) =>
        field(role + "." + k, ["调用", "Tokens", "API 美元"][i], c.stage_budgets[role]?.[k] ?? "", {
          ...(i === 2 ? decimal : num()),
          placeholder: "—",
        })
      )
      .map((html, i) => (i === 2 ? apiOnly(c, html) : html))
      .join("")}
    ${field(role + ".output", "单次输出", c.stage_output_tokens[role] ?? "", { ...num(16, 1000000), placeholder: String(c.max_output_tokens) })}</div>`;
}
/** @param {import("./models.js").ModelMenu} [menu] */
export function settingsPage(m, roles, menu = {}, standards = {}, pricing = undefined) {
  const c = m.config;
  if (!c) return callout("请在课题目录中修复 config.json 后刷新。", "warning");
  const checks = m.doctor.checks,
    prices = Object.entries(c.prices_per_million),
    codex = viaCodex(c);
  const timeout = subscriptionTimeout(m);
  return `<form data-form="config" autocomplete="off">
    <fieldset ${blocked(m) ? "disabled" : ""}>
    <section class="card">${providerPanel(c)}
      <div id="model-pickers">${modelPickers(c, menu, c, checks.credentials)}</div>
      ${apiOnly(
        c,
        `<div id="price-guide">${codex ? "" : priceGuide(c, menu.catalog, standards, pricing)}</div>
      <div class="row-head"><h3>自定义单价</h3><div class="buttons">
        ${action("fill-prices", "列出未核实模型", "", "bare")}
        ${action("add-price", "添加自定义价", "plus", "small-button")}</div></div>
      <div data-list="prices">${prices.map(([model, rates]) => priceRow(model, rates, menu.catalog, standards)).join("")}</div>
      <small>仅当价格未核实或账户另有计价方案时填写。自定义价未填缓存读取价时按该档输入价计算。清空整行或移除后恢复自动匹配。</small>`
      )}
    </section>
    <section class="card">${head("累计预算")}
      <p data-openai ${codex ? "hidden" : ""} class="sub">三个上限同时生效，任一项为零都不会发起模型调用。已用额度与未确认预留均计入。单次输出设置每次 API 请求的输出上限。</p>
      <p data-codex ${codex ? "" : "hidden"} class="sub">调用次数和 Tokens 与 API 共用累计上限，任一项为零将暂停。保留已保存的美元上限与单价，订阅调用不计入 API 费用。单次输出用于预估，实际用量可能超出。</p>
      <div class="form-cols three">
        ${apiOnly(c, field("max_usd", "美元上限", c.budget.max_usd, { ...decimal, ...required }))}
        ${field("max_tokens", "Tokens 上限", c.budget.max_tokens, integer(0, 1e12))}
        ${field("max_calls", "调用次数上限", c.budget.max_calls, integer(0, 1e12))}
      </div>
      <div data-codex ${codex ? "" : "hidden"}>
        ${timeout ? callout(timeout, "warning") : ""}
        <p class="sub">订阅模式从启动该次模型请求开始计时。长文写作和独立审稿可能需要更长时间。到时会终止本次请求，保存检查点并等待手动恢复。</p>
      </div>
      <div class="form-cols">
        ${Object.entries(limits)
          .slice(0, 4)
          .map(([key, range], i) =>
            field(key, ["单次输出（tokens）", "请求超时（秒）", "并发数", "最大返修次数"][i], c[key], integer(...range))
          )
          .join("")}
      </div>
      ${details(
        "分阶段上限",
        `<p class="sub">留空即不额外限制该项。单次输出留空时使用全局值。</p>
        ${roles.map(r => (r === "probe" ? apiOnly(c, stageRow(r, c)) : stageRow(r, c))).join("")}`,
        !!Object.keys(c.stage_budgets).length
      )}
    </section>
    <section class="card">${head("资料使用方式", "默认先分析问题，再根据具体需要查找授权片段。模型参考仅用于理解模型和定义，不可引用。")}
      <p class="sub">两种模式均在写稿前独立核查每条命题的已有结果和证明思路。系统在本机检索获准使用的参考原文，只向公开索引发送你填写的检索词。</p>
      <label class="field"><span>文献核查模式</span>
        <select name="literature_mode">
          <option value="on_demand"${exhaustive(c) ? "" : " selected"}>按需查找（推荐）</option>
          <option value="exhaustive"${exhaustive(c) ? " selected" : ""}>逐项核查（兼容模式）</option>
        </select>
        <small data-openai ${codex ? "hidden" : ""}>逐项核查会在探索前研读授权文献、逐条核对候选证据，可能消耗大量步骤和 API 额度。</small>
        <small data-codex ${codex ? "" : "hidden"}>逐项核查会在探索前研读授权文献、逐条核对候选证据，可能消耗大量步骤和订阅额度。</small>
      </label>
    </section>
    <section class="card">${head("工具权限与公开检索", "默认关闭联网检索、原文下载、共享与本机编译。请按课题需要逐项开启。")}
      <div class="check-list">${Object.entries(tools)
        .map(([k, [title, hint]]) => check(k, title, c.tools[k], hint))
        .join("")}</div>
      ${field("public_queries", "允许公开的检索词", c.public_queries.join("\n"), { rows: 3, hint: "每行一组，最多 12 组。请勿填写未公开内容。文献溯源时会自动执行新批准的查询。若已因缺少原文停止，修改检索范围后可从资料页重新分析。" })}
      ${field("results_per_query", "每组最多返回条数", c.results_per_query, integer(1, 10))}
    </section></fieldset>
    <div class="save-bar"><small>仅保存配置，不会发起调用。</small>
    ${submit(m.setup ? "保存并检查" : "保存配置", "done", blocked(m))}</div></form>
    ${
      codex
        ? ""
        : `<section data-openai class="card">${head(
            "单次 API 连通测试",
            "可选。只发送合成 JSON 任务，须另设小额上限并确认。计入课题累计预算。",
            action("probe", "设置测试上限", "", "", "", blocked(m))
          )}</section>`
    }`;
}

export function readConfig(data, roles, standards = {}, modelCatalog = undefined, saved = undefined) {
  const choices = readModels(data),
    codex = viaCodex(choices);
  const c = {
    ...choices,
    literature_mode: text(data, "literature_mode") || "on_demand",
    tools: {},
    stage_budgets: {},
    stage_output_tokens: {},
    prices_per_million:
      codex && saved ? saved.prices_per_million : readPrices(data, selectedPrices(choices, modelCatalog, standards)),
    budget: {},
    public_queries: text(data, "public_queries")
      .split(/\r?\n/)
      .map(x => x.trim())
      .filter(Boolean),
  };
  for (const k of budgets) c.budget[k] = k === "max_usd" ? text(data, k) : Number(text(data, k));
  if (codex && saved) c.budget.max_usd = saved.budget.max_usd;
  for (const k of Object.keys(limits)) c[k] = Number(text(data, k));
  for (const k of Object.keys(tools)) c.tools[k] = data.has(k);
  for (const r of roles) {
    if (codex && saved && r === "probe") {
      if (saved.stage_budgets[r]) c.stage_budgets[r] = saved.stage_budgets[r];
      if (saved.stage_output_tokens[r]) c.stage_output_tokens[r] = saved.stage_output_tokens[r];
      continue;
    }
    const caps = {};
    for (const k of budgets) {
      const v = codex && saved && k === "max_usd" ? (saved.stage_budgets[r]?.max_usd ?? "") : text(data, r + "." + k);
      if (v !== "") caps[k] = k === "max_usd" ? v : Number(v);
    }
    if (Object.keys(caps).length) c.stage_budgets[r] = caps;
    const output = text(data, r + ".output");
    if (output) c.stage_output_tokens[r] = Number(output);
  }
  return c;
}

export function sourceDialog(doc = null, linkOnly = false, inferred = "", config = undefined) {
  const d = doc || {};
  const fields = `<div class="form-cols">
      ${field("id", "文献 ID", d.id, { required: linkOnly, readonly: !!doc, placeholder: linkOnly ? "如 Note2026" : "自动生成", attrs: 'pattern="[A-Za-z][A-Za-z0-9_\\-]{0,47}"' })}
      ${field("year", "出版年份", d.year, {
        required: linkOnly,
        attrs: 'inputmode="numeric" pattern="[0-9]{4}"',
        placeholder: "四位年份",
        hint: linkOnly ? "" : "手稿未注明年份时请留空。",
      })}
      ${field("title", "原文标题", d.title, { required: linkOnly, wide: true })}
      ${field("authors", "作者", d.authors, { required: linkOnly })}
      ${field("version", "文献版本", d.version, { required: linkOnly, placeholder: "期刊版、预印本版本号等" })}
      ${field("doi", "DOI", d.doi, { placeholder: "10.…" })}
      ${field("url", "公开链接", d.url, { type: "url", placeholder: "https://…" })}
    </div>`;
  const origin = linkOnly
    ? `<p class="sub">尚未取得原文时，请填写书目并提供 DOI 或公开链接，之后可以补充文件。</p>${fields}`
    : `${doc ? line("当前资料", sourceName(doc)) : ""}
    <p class="sub">只需选择原文，无需填写书目。授权后可按用途查阅。</p>
    <label class="dropzone" data-drop>${icon("upload")}<span><strong>${d.original ? "选择替换文件，留空保留当前原文" : "选择文件或拖放到这里"}</strong>
      <small data-filename>PDF 最大 32 MiB，UTF-8 的 TXT、TeX、Markdown 最大 1 MiB</small></span>
      <input class="sr" type="file" name="source-file" accept=".pdf,.md,.txt,.tex" aria-label="选择文献原文"></label>`;
  return dialog(
    doc ? "更新资料与授权" : linkOnly ? "登记公开链接" : "上传本地原文",
    `${origin}
    <label class="field"><span>资料用途</span>
      <select name="purpose">
        ${d.purpose ? "" : `<option value="" selected>自动（${inferred ? "当前为" + sourcePurpose(inferred) : "保存后可调整"}）</option>`}
        <option value="model"${d.purpose === "model" ? " selected" : ""}>模型参考 · 仅查模型和定义，不可引用</option>
        <option value="reference"${d.purpose === "reference" ? " selected" : ""}>参考文献 · 引用前独立核对</option>
      </select>
    </label>
    ${check("allow_api", "允许 " + providerName(config) + " 读取此项", d.allow_api, "确认运行后将向 OpenAI 发送此项元数据及所需文本。切换执行方式后将重新确认授权。")}
    ${check("required", "启动前必须备齐并授权这份原文", d.required, "缺文件或未授权时将阻止研究启动。勾选此项不会要求逐条核查。")}
    ${linkOnly ? "" : details("书目信息（选填）", fields)}
    ${doc ? callout("修改资料将重新核查相关结论。旧版本及费用记录保留。", "warning") : ""}`,
    submit(doc ? "保存资料与授权" : "保存到本机"),
    "source"
  );
}

export function readSource(data, editing = false) {
  const source = { allow_api: data.has("allow_api"), required: data.has("required") };
  const purpose = text(data, "purpose");
  if (purpose) source["purpose"] = purpose;
  for (const key of ["id", "title", "authors", "year", "version", "doi", "url"])
    if (editing || text(data, key)) source[key] = text(data, key);
  return source;
}

function researchScope(m, c) {
  const s = m.state;
  return (
    line("科研执行方式", providerName(c)) +
    line("课题", s.brief.topic) +
    textBox("问题描述与研究目标", s.brief.goal) +
    modelSummary(m) +
    (s.claims?.[s.target]?.statement ? textBox("当前主命题", s.claims[s.target].statement) : "") +
    line("当前阶段", currentStage(s, c)) +
    callout(readingPolicy(c, s), exhaustive(c) ? "warning" : "info")
  );
}
export function launchForm(m, probe = false) {
  return dialog(
    probe ? "设置单次连通测试" : "检查运行范围",
    probe
      ? `${callout("仅发送一次合成任务，消耗 OpenAI API 额度。不会发送课题内容、文献或启动研究。")}
      ${field("max_usd", "本次最高美元费用", "", { ...decimal, ...required })}
      ${field("max_tokens", "本次 tokens 上限", "", integer(1, 1e12))}`
      : `${researchScope(m, m.config)}
      ${field("max_steps", "本次最多执行的步骤数（可选）", "", {
        ...num(1),
        placeholder: "留空则持续到暂停或完成",
        hint: "到达本次步数会暂停，可从检查点恢复。一个步骤可能包含多次模型调用，仍受累计预算和阶段上限约束。",
      })}`,
    submit(viaCodex(m.config) ? "检查授权与额度" : "检查授权与费用", "next"),
    probe ? "test-limits" : "run-limits"
  );
}

export function confirmation(m, terms) {
  const { config: c, usage, options, models } = terms;
  const probe = options.action === "probe",
    codex = viaCodex(c);
  const timeout = subscriptionTimeout(m, c);
  const title = probe ? "确认单次 API 测试" : options.action === "resume" ? "确认恢复研究" : "确认启动研究";
  const price = (title, r) => {
    if (codex) return line(title, r.model + " · " + (r.effort || "CLI 默认"));
    const rates = c.prices_per_million[r.model];
    return `<div class="rate-sheet">${line(title, r.model + " · " + (r.effort || "默认推理"))}
      ${r.price_source ? `<small>${priceSource(r.price_source)}</small>` : ""}
      ${rates ? rateLines(rates) : callout("未取得有效单价，请核对配置。", "warning")}</div>`;
  };
  return dialog(
    title,
    `${callout(
      probe
        ? "Pólya 将向 OpenAI API 发送一次合成 JSON 任务，不含课题内容。"
        : codex
          ? "后台研究将通过本机 Codex 的 ChatGPT 登录向 OpenAI 发送下列课题及授权资料。使用订阅额度，可能受账户额外积分设置影响。达到限额后暂停，不会回退到 API。关闭此页不会停止研究。"
          : "Pólya 将启动独立后台 CLI，使用 OpenAI API 额度。关闭此页不会停止研究。",
      "warning"
    )}
     ${!probe && m.state ? researchScope(m, c) : ""}
     ${line("本机目录", m.path, true)}${line("检查点", "R" + m.status.revision)}
     ${
       codex
         ? "<small>各角色使用独立上下文，工具权限仍由 Pólya 控制。单次输出用于预估，实际用量可能超出。</small>"
         : "<small>每百万 tokens 单价依次为输入、输出、缓存命中读取。分档以单次总输入（含缓存读写）为准。</small>"
     }
     ${price("研究模型", models.write)}
     ${probe ? "" : price("审稿模型", models.referee)}
     ${probe ? "" : callout("每条命题在写稿前需独立核查已有结果与证明思路。补查原文、核实出处和复查可能增加调用次数，均受预算限制。")}
     ${timeout ? callout(timeout, "warning") : codex ? line("单次请求超时", fmt(c.timeout_seconds) + " 秒") : ""}
     ${codex ? "" : pricingSource(terms.pricing) + cacheWrites([models.write.model, probe ? "" : models.referee.model], terms.pricing)}
     ${line("累计预算", (codex ? "" : money(c.budget.max_usd) + " · ") + fmt(c.budget.max_tokens) + " tokens · " + c.budget.max_calls + " 次")}
     ${
       codex
         ? line(
             "累计已用",
             fmt(usage.total_tokens) +
               " tokens · " +
               fmt(usage.calls) +
               " 次，另预留 " +
               fmt(usage.reserved_tokens) +
               " tokens"
           )
         : line("已用与预留", money(usage.estimated_usd) + " + " + money(usage.reserved_usd))
     }
     ${
       probe
         ? line("本次上限", money(options.max_usd) + " · " + fmt(options.max_tokens) + " tokens · 1 次")
         : line("本次步骤", options.max_steps ?? "直至暂停或结束") +
           line("将发送", "课题描述与条件、相关研究材料及写作规则") +
           line(
             "授权资料",
             terms.shared
               .map(k => {
                 const doc = m.state?.sources[k];
                 return doc
                   ? k +
                       " · " +
                       sourceName(doc) +
                       " (" +
                       [doc.version, doc.original ? "含原文" : "书目"].filter(Boolean).join("，") +
                       ") · " +
                       sourcePurpose(purposeOf(doc, m))
                   : k;
               })
               .join("、") || "无"
           ) +
           line(
             "工具",
             Object.keys(c.tools)
               .filter(k => c.tools[k])
               .map(label)
               .join("、") || "均未开启"
           ) +
           line("公开检索词", c.public_queries.join(" · ") || "无")
     }
     ${!probe && m.state ? details("核对课题输入", `<pre>${e(JSON.stringify(m.state.brief, null, 2))}</pre>`) : ""}
     ${!probe && c.public_queries.length ? callout("检索词会公开发送。检索返回的书目可供模型筛选，原文读取仍受工具权限限制。") : ""}
     ${details("查看完整配置", `<pre>${e(JSON.stringify(c, null, 2))}</pre>`)}
     ${check("confirm", probe ? "我同意本次测试的 API 费用" : codex ? "我已核对资料授权与额度，同意使用当前 Codex 订阅" : "我已核对课题、资料授权及预算，同意本次 API 调用", false, "", true)}`,
    submit(title, "play"),
    "launch"
  );
}
