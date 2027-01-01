// The CLI describes its own picker. API visibility is an independent signal.
import { esc as e, action, callout, line, time, viaCodex } from "./ui.js";

/** @typedef {import("../../contracts").ResearchModelCatalog} Catalog */
/** @typedef {import("../../contracts").ResearchModelDefaults & {provider?:string}} Choices */
/** @typedef {{catalog?:Catalog, pending?:boolean, error?:string, provider?:string}} ModelMenu */

// In config, null inherits and the empty string suppresses the API parameter.
export function readModels(data) {
  const value = k => String(data.get(k) ?? "").trim();
  const effort = k => (value(k) === "-" ? "" : value(k) || null);
  return {
    ...(data.has("provider") ? { provider: value("provider") } : {}),
    model: value("model"),
    review_model: value("review_model"),
    reasoning_effort: effort("reasoning_effort"),
    review_reasoning_effort: effort("review_reasoning_effort"),
  };
}

/** @param {Choices} c @param {Catalog} [catalog] */
export function effectiveModels(c, catalog) {
  const env = viaCodex(c) ? undefined : catalog?.defaults;
  const model = c.model || env?.model || "";
  const reasoning_effort = c.reasoning_effort ?? env?.reasoning_effort ?? "";
  return {
    model,
    reasoning_effort,
    review_model: c.review_model || env?.review_model || model,
    review_reasoning_effort: c.review_reasoning_effort ?? env?.review_reasoning_effort ?? reasoning_effort,
  };
}

function option(value, label, current) {
  return `<option value="${e(value)}"${value === current ? " selected" : ""}>${e(label)}</option>`;
}
/** @param {Catalog} [catalog] */
export function modelOptions(current, placeholder, catalog, compact = false) {
  const models = catalog?.models || [];
  let html = option("", placeholder, current);
  if (current && !models.some(m => m.id === current))
    html += option(current, current + (compact ? "" : "（保留现值）"), current);
  for (const cli of [true, false]) {
    const choices = models.filter(m => m.cli === cli);
    if (!choices.length) continue;
    html += `<optgroup label="${cli ? "Codex CLI" : "仅 API 目录 · 未确认支持科研"}">`;
    for (const m of choices) {
      const label = m.label !== m.id ? m.label + " · " + m.id : m.id;
      html += option(m.id, compact ? m.id : label + (m.api === false ? "（API 未列出）" : ""), current);
    }
    html += "</optgroup>";
  }
  return html;
}

function effortOptions(value, inherit, model, codex, writer) {
  const current = value === null ? "" : value || "-";
  let html =
    codex && writer
      ? option(value === "" ? "-" : "", "CLI 默认", current)
      : option("", inherit, current) + option("-", codex ? "CLI 默认（省略参数）" : "API 默认（省略参数）", current);
  if (value && !model?.efforts.includes(value)) html += option(value, value + "（保留现值）", current);
  for (const level of model?.efforts || [])
    html += option(level, level + (level === model.default_effort ? "（CLI 默认）" : ""), current);
  return html;
}

const roles = [
  ["", "研究与写作"],
  ["review_", "独立审稿"],
];
// Only explicit model changes can clear a stale level. A directory refresh
// must never modify an existing selection or a user's pending edits.
export function resetIncompatible(c, changed, catalog) {
  if (!catalog || !["model", "review_model"].includes(changed)) return "";
  const active = effectiveModels(c, catalog),
    messages = [];
  for (const [prefix, title] of roles) {
    const key = prefix + "model",
      level = prefix + "reasoning_effort";
    const followsWriter =
      prefix && changed === "model" && !c.review_model && (viaCodex(c) || !catalog.defaults.review_model);
    if (!c[level] || (key !== changed && !followsWriter)) continue;
    const model = catalog.models.find(m => m.id === active[key]);
    if (!model?.efforts.includes(c[level])) {
      messages.push(`${title}模型未列出 ${c[level]}，已改用 ${viaCodex(c) ? "CLI" : "API"} 默认。`);
      c[level] = "";
    }
  }
  return messages.join(" ");
}

// A new pairing must not carry over an unsupported effort. Existing settings
// remain editable even when a cached/offline directory omits the saved value.
export function pairingError(c, saved, catalog) {
  const codex = viaCodex(c);
  if (codex && !c.model) return "请选择 Codex 研究与写作模型。";
  if (codex && (!catalog || !catalog.models.some(m => m.cli)))
    return "请使用 ChatGPT 登录本机 Codex CLI，再刷新模型目录。";
  if (!catalog) return "";
  const active = effectiveModels(c, catalog),
    before = effectiveModels(saved, catalog);
  for (const [prefix, title] of roles) {
    const key = prefix + "model",
      level = prefix + "reasoning_effort";
    const selected = catalog.models.find(m => m.id === active[key] && (!codex || m.cli));
    if (codex && !selected) return `${title}模型未在 Codex 目录中列出，请重新选择。`;
    const options = selected?.efforts || [];
    if (!active[level] || options.includes(active[level]) || (!codex && !options.length && c[level] === null)) continue;
    if (codex || active[key] !== before[key] || active[level] !== before[level])
      return `${title}模型的目录未列出 ${active[level]}，请重新选择推理级别或使用 ${codex ? "CLI" : "API"} 默认。`;
  }
  return "";
}

function limitStatus(catalog) {
  const windows = catalog?.subscription_limits || [];
  if (!windows.length) return catalog ? "<small>未取得订阅限额。请在 Codex 中查看剩余额度。</small>" : "";
  return `<div class="subscription-limits"><strong>Codex 账户用量</strong>
    ${windows
      .map(({ window_minutes: n, used_percent: used, resets_at: reset }) => {
        const window = !n
          ? "用量窗口"
          : n % 1440 === 0
            ? n / 1440 + " 天"
            : n % 60 === 0
              ? n / 60 + " 小时"
              : n + " 分钟";
        const at = reset ? " · " + time(reset * 1000) + " 重置" : "";
        return line(window, "已用 " + used + "%" + at);
      })
      .join("")}
    <small>全账户共享，重置时间按本地时区显示。刷新目录可更新。</small></div>`;
}

function picker(name, title, options, hint = "") {
  return `<label class="field"><span>${e(title)}</span><select name="${name}" aria-label="${e(title)}">${options}</select>${hint ? `<small>${e(hint)}</small>` : ""}</label>`;
}
/** @param {Choices} c @param {ModelMenu} menu */
export function modelPickers(c, menu = {}, saved = c, credentials = "ok") {
  const { pending, error } = menu,
    codex = viaCodex(c);
  // Only CLI-visible models may be used with a subscription. Never inherit
  // the API key's model or effort, even while changing providers mid-refresh.
  const catalog =
    codex && menu.catalog
      ? { ...menu.catalog, models: menu.catalog.models.filter(m => m.cli).map(m => ({ ...m, api: null })) }
      : menu.catalog;
  const env = codex ? undefined : catalog?.defaults,
    active = effectiveModels(c, catalog);
  const cli = { live: "实时", cache: "本机缓存", unavailable: "不可用" };
  const status = pending
    ? "正在读取模型目录…"
    : !catalog
      ? "模型目录不可用"
      : error
        ? "正在使用上次读取的目录"
        : `Codex CLI · ${cli[catalog.cli_source]}` +
          (codex ? "" : `　OpenAI API · ${catalog.api_source === "live" ? "实时" : "未核实"}`);
  const notices = [...(catalog?.notices || [])];
  if (error) notices.unshift("读取失败，已保留当前选择。" + error);
  if (catalog && !catalog.models.length && !notices.length) notices.push("目录为空，请检查本机设置后刷新。");
  if (!codex && credentials !== "ok")
    notices.push(
      (catalog?.api_source === "unavailable" && catalog.notices.length ? "" : credentials) +
        "更新 API 凭证后请重启本机服务。"
    );
  const problem = codex && (pending || !catalog?.models.length || !c.model) ? "" : pairingError(c, saved, catalog);
  const fields = roles
    .map(([prefix, title]) => {
      const key = prefix + "model",
        level = prefix + "reasoning_effort";
      const model = catalog?.models.find(m => m.id === active[key]);
      const inherited = codex
        ? prefix
          ? "跟随研究模型"
          : "请选择 Codex 模型"
        : prefix && !catalog
          ? "按环境或研究模型"
          : prefix && !env?.review_model
            ? "跟随研究模型"
            : !prefix && catalog && !env?.model
              ? "选择模型（环境未设置）"
              : "使用环境配置";
      const base = prefix ? env?.review_model || active.model : env?.model;
      const defaultLevel = prefix ? env?.review_reasoning_effort : env?.reasoning_effort;
      const inheritEffort = codex
        ? prefix
          ? "跟随研究级别"
          : "CLI 默认"
        : prefix && !catalog
          ? "按环境或研究级别"
          : prefix && defaultLevel == null
            ? "跟随研究级别"
            : "使用环境配置";
      const fallback = defaultLevel ?? (prefix ? active.reasoning_effort : "");
      const hint =
        !catalog || !active[key]
          ? ""
          : codex
            ? !model
              ? "该模型未在 Codex 目录中列出。"
              : ""
            : !model
              ? "当前模型未在目录中找到，请核对 API 权限。"
              : model.api === false
                ? "API 目录未列出该模型，请核对权限。"
                : !model.cli
                  ? "仅在 API 目录中列出，未确认支持科研。"
                  : "";
      const levelHint =
        !catalog || !active[key]
          ? ""
          : !model?.efforts.length
            ? "目录未提供该模型的推理级别。"
            : active[level] && !model.efforts.includes(active[level])
              ? "当前推理级别未在 CLI 目录中列出。"
              : "";
      return `<div class="form-cols">
      ${picker(key, title + "模型", modelOptions(c[key], inherited + (base ? " · " + base : ""), catalog), hint)}
      ${picker(level, title + "推理级别", effortOptions(c[level], inheritEffort + (catalog && (!codex || prefix) ? " · " + (fallback || (codex ? "CLI 默认" : "API 默认")) : ""), model, codex, !prefix), levelHint)}
    </div>`;
    })
    .join("");
  return `<div class="row-head model-status"><div role="status">${e(status)}</div>
    ${action("refresh-models", "刷新目录", "refresh", "small-button", "", pending)}</div>
    ${notices.length ? callout(notices.join(" "), "warning") : ""}
    ${fields}${problem ? callout(problem, "warning") : ""}
    ${
      codex
        ? `<small>模型和推理级别取自本机 Codex CLI，启动时再次核对登录与可用模型。</small>${limitStatus(catalog)}`
        : "<small>推理级别来自 Codex CLI。模型和级别能否用于科研，以 OpenAI API 实际支持为准。</small>"
    }`;
}
