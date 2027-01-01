import test from "node:test";
import assert from "node:assert/strict";
import {
  readBrief,
  readConfig,
  readSource,
  sameFields,
  home,
  newPage,
  openPage,
  sourceDialog,
  briefFields,
  confirmation,
  settingsPage,
  launchForm,
  periodicDraft,
  periodicPreview,
  scopeChanged,
  mergeRefs,
  pendingRefs,
  priceRow,
  priceKeys,
  priceGuide,
  quoteOrigin,
} from "../../../web/static/research/setup.js";
import {
  modelPickers,
  effectiveModels,
  pairingError,
  readModels,
  resetIncompatible,
} from "../../../web/static/research/models.js";
import {
  dependencyLayout,
  evidencePagesPath,
  excerptView,
  claimView,
  paperPage,
  reviewsPage,
  sourcesPage,
} from "../../../web/static/research/records.js";
import {
  barriers,
  toolbar,
  desk,
  recordDiff,
  usage,
  cacheDetails,
  costBreakdown,
  upgradeNotice,
} from "../../../web/static/research/views.js";
import { money, currentStage } from "../../../web/static/research/ui.js";

const inherited = { model: "", review_model: "", reasoning_effort: null, review_reasoning_effort: null };
const catalog = {
  models: [
    { id: "writer", label: "Writer <x>", efforts: ["low", "high"], default_effort: "high", cli: true, api: true },
    { id: "reader", label: "Reader", efforts: ["low"], default_effort: "low", cli: true, api: false },
    { id: "only-api", label: "Only API", efforts: [], default_effort: null, cli: false, api: true },
  ],
  defaults: { ...inherited, model: "writer", reasoning_effort: "low" },
  notices: [],
  api_source: "live",
  cli_source: "live",
};
const options = (html, name) => html.split('<select name="' + name + '"')[1].split("</select>")[0];

test("models and prices are selectors, with CLI levels scoped to each effective model", () => {
  const choices = { ...inherited, review_model: "reader" };
  const html = modelPickers(choices, { catalog });
  assert.equal((html.match(/<select /g) || []).length, 4);
  assert.doesNotMatch(html, /<input|Writer <x>/);
  for (const name of ["model", "review_model"]) {
    assert.match(options(html, name), /Writer &lt;x&gt;/);
    assert.match(options(html, name), /API 未列出/);
    assert.match(options(html, name), /仅 API 目录/);
  }
  assert.match(options(html, "reasoning_effort"), /high（CLI 默认）/);
  assert.match(options(html, "review_reasoning_effort"), /low（CLI 默认）/);
  assert.doesNotMatch(options(html, "review_reasoning_effort"), /value="high"/);
  const unknown = modelPickers({ ...choices, model: "only-api" }, { catalog });
  assert.doesNotMatch(options(unknown, "reasoning_effort"), /value="(low|high)"/);
  assert.match(unknown, /目录未提供/);
  const prices = options(priceRow("older", {}, catalog), "price.model");
  assert.match(prices, /value="older" selected/);
  assert.match(prices, /value="writer"/);
  assert.match(prices, /value="only-api"/);
});

test("review inheritance uses unsaved writer choices and respects explicit parameter suppression", () => {
  const unsaved = { ...inherited, model: "reader", reasoning_effort: "high" };
  assert.deepEqual(effectiveModels(unsaved, catalog), {
    ...unsaved,
    review_model: "reader",
    review_reasoning_effort: "high",
  });
  const env = { ...catalog, defaults: { ...catalog.defaults, review_model: "only-api", review_reasoning_effort: "" } };
  assert.deepEqual(effectiveModels(unsaved, env), {
    ...unsaved,
    review_model: "only-api",
    review_reasoning_effort: "",
  });
  const explicit = readModels(
    new Map([
      ["model", "writer"],
      ["reasoning_effort", "-"],
      ["review_reasoning_effort", ""],
    ])
  );
  assert.deepEqual(explicit, { ...inherited, model: "writer", reasoning_effort: "" });
  assert.equal(effectiveModels(explicit, catalog).review_reasoning_effort, "");
  assert.match(options(modelPickers(explicit, { catalog }), "reasoning_effort"), /value="-" selected/);
  assert.match(options(modelPickers(explicit, { catalog }), "review_reasoning_effort"), /value="" selected/);
});

test("switching models cannot silently carry over an incompatible explicit or inherited effort", () => {
  const saved = { ...inherited, model: "writer", reasoning_effort: "high" };
  assert.match(pairingError({ ...saved, model: "reader" }, saved, catalog), /研究与写作.*high/);
  assert.match(pairingError({ ...saved, review_model: "reader" }, saved, catalog), /独立审稿.*high/);
  assert.match(pairingError({ ...saved, model: "only-api" }, saved, catalog), /研究与写作.*high/);
  assert.equal(pairingError({ ...saved, review_model: "reader", review_reasoning_effort: "" }, saved, catalog), "");
  assert.equal(pairingError({ ...saved, model: "reader", reasoning_effort: "low" }, saved, catalog), "");
  const both = { ...saved, model: "reader", review_reasoning_effort: "high" };
  assert.equal(resetIncompatible(both, "", catalog), "");
  assert.equal(both.reasoning_effort, "high");
  assert.match(resetIncompatible(both, "model", catalog), /研究与写作.*独立审稿/);
  assert.equal(both.reasoning_effort, "");
  assert.equal(both.review_reasoning_effort, "");
  const separate = { ...saved, model: "reader", review_model: "writer", review_reasoning_effort: "high" };
  resetIncompatible(separate, "model", catalog);
  assert.equal(separate.reasoning_effort, "");
  assert.equal(separate.review_reasoning_effort, "high");
});

test("missing, empty and stale catalogs retain existing choices without inventing a fallback", () => {
  const saved = { ...inherited, model: "legacy", reasoning_effort: "other" };
  for (const menu of [
    { pending: true },
    { error: "<offline>" },
    { catalog: { ...catalog, models: [] } },
    { catalog: { ...catalog, cli_source: "cache", api_source: "unavailable", notices: ["No <access>"] } },
  ]) {
    const html = modelPickers(saved, menu);
    assert.match(options(html, "model"), /value="legacy" selected/);
    assert.match(options(html, "reasoning_effort"), /value="other" selected/);
    assert.equal(pairingError(saved, saved, menu.catalog), "");
    assert.doesNotMatch(html, /<access>|<offline>/);
    assert.match(html, /正在读取|读取失败|目录为空|本机缓存/);
  }
});

test("subscription picks CLI options and never borrows API model defaults or undisclosed levels", () => {
  const menu = {
    catalog: {
      ...catalog,
      defaults: {
        model: "only-api",
        review_model: "only-api",
        reasoning_effort: "high",
        review_reasoning_effort: "high",
      },
      subscription_limits: [
        { window_minutes: 300, used_percent: 23, resets_at: 1800000000 },
        { window_minutes: 10080, used_percent: 64, resets_at: 1800123456 },
      ],
    },
  };
  const blank = { ...inherited, provider: "codex" };
  assert.equal(effectiveModels(blank, menu.catalog).model, "");
  assert.match(pairingError(blank, inherited, menu.catalog), /请选择 Codex/);
  const c = { ...blank, model: "reader" };
  const html = modelPickers(c, menu, inherited, "missing key");
  assert.match(html, /5 小时[^]*已用 23%[^]*重置[^]*7 天[^]*已用 64%/);
  assert.match(options(html, "review_model"), /跟随研究模型 · reader/);
  assert.match(options(html, "review_reasoning_effort"), /跟随研究级别 · CLI 默认/);
  assert.match(options(html, "model"), /Writer &lt;x&gt;/);
  assert.doesNotMatch(html, /only-api|API 默认|使用环境配置|API 未列出|missing key/);
  assert.doesNotMatch(options(html, "reasoning_effort"), /high/);
  assert.equal(pairingError(c, inherited, menu.catalog), "");
  assert.match(pairingError({ ...c, review_model: "only-api" }, c, menu.catalog), /独立审稿模型未在 Codex/);
  assert.match(pairingError(c, inherited, undefined), /ChatGPT 登录/);
  const mixed = { ...c, model: "writer", reasoning_effort: "high", review_model: "reader" };
  assert.match(pairingError(mixed, inherited, menu.catalog), /独立审稿[^]*CLI 默认/);
  assert.equal(pairingError({ ...mixed, review_reasoning_effort: "" }, inherited, menu.catalog), "");
  const change = { ...c, reasoning_effort: "high", review_reasoning_effort: "high" };
  assert.match(resetIncompatible(change, "model", menu.catalog), /研究与写作.*CLI 默认.*独立审稿.*CLI 默认/);
  assert.equal(change.reasoning_effort, "");
  assert.equal(change.review_reasoning_effort, "");
});

test("problem text and explicit question constraints survive a form round trip", () => {
  const entries = [
    ["topic", "研究问题"],
    ["goal", "给定 $k$，能否证明？"],
    ["applied", "on"],
    ["assumptions.id", "K"],
    ["assumptions", "$K\\in L^1$."],
    ["missing", "方程"],
    ["missing", "速度约定"],
    ["cases.id", "zero"],
    ["cases", "单独检查零波速"],
    ["target_tex", "$T = 1$"],
    ["constraints", "不改变目标"],
    ["preferences", " Preserve the author's convention. "],
  ];
  const body = new FormData();
  for (const [k, v] of entries) body.append(k, v);
  const result = readBrief(body);
  assert.equal(result.applied, true);
  assert.deepEqual(result.missing, ["方程", "速度约定"]);
  assert.equal(result.cases.zero, "单独检查零波速");
  assert.equal(result.preferences, " Preserve the author's convention. ");
  assert.ok(!Object.hasOwn(result, "model_tex"));
  body.set("model_tex", "  ");
  assert.deepEqual(readBrief(body), result);
  body.set("model_tex", " f(t,x,u) ");
  const locked = readBrief(body);
  assert.equal(locked.model_tex, "f(t,x,u)");
  assert.ok(scopeChanged(locked, result));
  assert.ok(scopeChanged(result, locked));
  assert.ok(!scopeChanged({ ...locked, preferences: "New style" }, locked));
  assert.ok(scopeChanged({ ...locked, model_tex: "f(u)" }, locked));
  assert.ok(sameFields(result, { ...result, cases: { zero: result.cases.zero } }));
  assert.ok(!sameFields(result, { ...result, goal: "assume continuous" }));
  body.append("assumptions.id", "K");
  body.append("assumptions", "不同定义");
  assert.throws(() => readBrief(body), /重复/);
  assert.throws(() => readBrief(new FormData()), /填写课题/);
});

test("configuration preserves disabled effort, cached rates and zero stage caps", () => {
  const form = new FormData();
  const fields = {
    model: "writer",
    review_model: "reader",
    reasoning_effort: "-",
    review_reasoning_effort: "",
    max_tokens: 25000,
    max_usd: "0.23",
    max_calls: 9,
    max_revisions: 0,
    max_output_tokens: 400,
    timeout_seconds: 12,
    concurrency: 2,
    results_per_query: 5,
    "write.max_calls": "0",
    "write.max_usd": "0.02",
    "referee.output": "999",
    arxiv: "on",
    public_queries: "first search\n\n   another  ",
  };
  for (const [k, v] of Object.entries(fields)) form.append(k, v);
  for (const key of ["writer", "reader"]) {
    form.append("price.model", key);
    form.append("price.input", "1.1");
    form.append("price.output", "2.1");
    form.append("price.cached_input", key === "writer" ? "0" : "");
  }
  const c = readConfig(form, ["write", "referee"]);
  assert.equal(c.reasoning_effort, "");
  assert.equal(c.review_reasoning_effort, null);
  assert.equal(c.prices_per_million.writer.cached_input, "0");
  assert.equal(c.prices_per_million.reader.cached_input, undefined);
  assert.deepEqual(c.stage_budgets, { write: { max_calls: 0, max_usd: "0.02" } });
  assert.deepEqual(c.stage_output_tokens, { referee: 999 });
  assert.deepEqual(c.public_queries, ["first search", "another"]);
  assert.equal(c.tools.arxiv, true);
  assert.equal(c.tools.share_arxiv, false);
  assert.equal(c.max_revisions, 0);
  assert.equal(money("0.000000001"), "$0.000000001");
  form.append("price.model", "reader");
  assert.throws(() => readConfig(form, []), /重复/);
});

const sol = "gpt-6.2-sol";
const standard = {
  input: "2",
  output: "10",
  cached_input: "0.10",
  long_threshold: 272000,
  long_input: "4",
  long_output: "15",
  long_cached_input: "0.20",
};
const astra = "gpt-6.3-astra";
const standards = {
  [sol]: standard,
  [astra]: {
    input: "8",
    output: "40",
    cached_input: "0.40",
    long_threshold: 272000,
    long_input: "16",
    long_output: "60",
    long_cached_input: "0.80",
  },
  flat: { input: "2", output: "9", cached_input: "0.05" },
};
const pricing = {
  url: "https://developers.openai.com/api/docs/pricing",
  checked_on: "2026-12-26",
  write_models: [astra, sol],
};
function priceForm(rows) {
  const data = new FormData();
  data.append("model", sol);
  for (const [model, rates] of rows) {
    data.append("price.model", model);
    for (const k of priceKeys) data.append("price." + k, rates[k] ?? "");
  }
  return data;
}

test("switching to subscription retains saved API budgets and custom quotes while disabling probes", () => {
  const m = evidencePage();
  const original = priceForm([["custom", { input: "10", output: "11" }]]);
  original.set("max_usd", "50");
  original.set("write.max_usd", "0");
  original.set("probe.max_tokens", "800");
  original.set("probe.output", "100");
  m.doctor = { checks: { credentials: "ok" } };
  m.config = readConfig(original, ["write", "probe"]);
  const api = settingsPage(m, ["write"], { catalog });
  assert.match(api, /name="provider" value="openai" checked/);
  assert.match(api, /data-action="probe"/);
  const codex = new FormData();
  codex.set("provider", "codex");
  codex.set("model", "reader");
  codex.set("max_calls", "500");
  codex.set("max_tokens", "10000000");
  codex.set("write.max_calls", "5");
  const saved = readConfig(codex, ["write", "probe"], standards, catalog, m.config);
  assert.equal(saved.provider, "codex");
  assert.deepEqual(saved.budget, { max_usd: "50", max_calls: 500, max_tokens: 10000000 });
  assert.deepEqual(saved.stage_budgets.write, { max_usd: "0", max_calls: 5 });
  assert.deepEqual(saved.stage_budgets.probe, { max_tokens: 800 });
  assert.equal(saved.stage_output_tokens.probe, 100);
  assert.deepEqual(saved.prices_per_million, m.config.prices_per_million);
  m.config = saved;
  const page = settingsPage(m, ["write"], { catalog });
  assert.match(page, /name="provider" value="codex" checked/);
  assert.match(page, /data-openai hidden disabled/);
  assert.match(page, /共用累计上限/);
  assert.match(page, /单次输出用于预估，实际用量可能超出/);
  assert.doesNotMatch(page, /单次输出上限（tokens）/);
  assert.doesNotMatch(page, /data-action="probe"|需核对 API 权限/);
  assert.match(sourceDialog(null, false, "", saved), /允许 Codex 订阅/);
  original.set("provider", "openai");
  const back = readConfig(original, ["write"], standards, catalog, saved);
  assert.equal(back.provider, "openai");
  assert.deepEqual(back.prices_per_million, saved.prices_per_million);
  assert.equal(back.budget.max_usd, "50");
});

test("a subscription resume asks for new consent and names the upload scope and shared caps", () => {
  const m = evidencePage();
  m.config = {
    ...readConfig(priceForm([]), []),
    provider: "codex",
    budget: { max_tokens: 25000, max_calls: 500, max_usd: "50" },
  };
  Object.assign(m.state, { brief: b, stage: "write" });
  const model = { model: "writer", price_source: "subscription", rates: null };
  const terms = {
    config: m.config,
    usage: { total_tokens: 1234, calls: 127 },
    options: { action: "resume" },
    pricing,
    shared: ["S"],
    models: { write: model, referee: model },
  };
  const prompt = confirmation(m, terms);
  assert.match(prompt, /确认恢复研究/);
  assert.match(prompt, /Codex 的 ChatGPT 登录向 OpenAI 发送[^]*不会回退到 API/);
  assert.match(prompt, /独立上下文[^]*25,000 tokens · 500 次[^]*1,234 tokens · 127 次[^]*Example/);
  assert.match(prompt, /同意使用当前 Codex 订阅/);
  assert.doesNotMatch(prompt, /单价|价格|同意本次 API 调用|name="confirm" checked/);
  assert.match(launchForm(m), /Codex 订阅[^]*检查授权与额度/);
});

test("old flat and new tiered rows round-trip independently, keeping optional cached zero", () => {
  const flat = { input: "1", output: "2" };
  const tiered = {
    input: "3",
    output: "5",
    long_threshold: 100,
    long_input: "7",
    long_output: "8",
    long_cached_input: "0",
  };
  const form = priceForm([
    ["old", flat],
    [sol, standard],
    ["custom", tiered],
  ]);
  assert.deepEqual(readConfig(form, [], standards).prices_per_million, { old: flat, [sol]: standard, custom: tiered });
  assert.match(priceRow(sol, standard, catalog, standards), /class="long-rates" open/);
  assert.doesNotMatch(priceRow("old", flat, catalog, standards), /class="long-rates" open/);
  assert.deepEqual(readConfig(priceForm([[sol, {}]]), [], standards).prices_per_million, {});
  assert.throws(() => readConfig(priceForm([[sol, flat]]), [], standards), /长档.*Standard/);
  assert.throws(
    () => readConfig(priceForm([[sol, { ...standard, long_threshold: 272001 }]]), [], standards),
    /272,000/
  );
  assert.throws(() => readConfig(priceForm([["other", { ...flat, long_cached_input: "0" }]]), [], standards), /长档/);
  for (const threshold of [-1, 0, 0.5])
    assert.throws(() => readConfig(priceForm([["other", { ...tiered, long_threshold: threshold }]]), []), /正整数/);
});

test("effective prices follow both roles automatically without storing Standard as an override", () => {
  const env = { ...catalog, defaults: { ...inherited, model: astra } };
  const data = priceForm([]);
  data.set("model", "");
  data.set("max_calls", "9");
  const html = priceGuide(inherited, env, standards, pricing, data);
  assert.match(html, /Standard · 自动匹配/);
  assert.equal(html.match(/<div class="rate-sheet">/g).length, 1);
  assert.match(html, /研究与写作、独立审稿/);
  assert.match(html, /\$8\.00 \/ \$40\.00 \/ \$0\.40/);
  assert.match(html, /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
  assert.match(html, /href="https:\/\/developers\.openai\.com\/api\/docs\/pricing".*2026-12-26/);
  assert.match(html, /缓存命中读取/);
  assert.match(html, /30 分钟.*1\.25×.*12 小时.*2\.5×/);
  assert.doesNotMatch(html, /fill-standard|price\.model|<input/);
  assert.deepEqual(readConfig(data, [], standards, env).prices_per_million, {});
  assert.equal(readConfig(data, [], standards, env).budget.max_calls, 9);
  const both = priceGuide({ ...inherited, review_model: sol }, env, standards, pricing);
  assert.match(both, /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
  assert.match(both, /\$4\.00 \/ \$15\.00 \/ \$0\.20/);
  const unknown = priceGuide({ ...inherited, model: astra + "-other" }, env, standards, pricing);
  assert.match(unknown, /价格未核实/);
  assert.doesNotMatch(unknown, /\$|自动匹配|1\.25×/);
  const flat = priceGuide({ ...inherited, model: "flat" }, env, standards, pricing);
  assert.match(flat, /统一单价.*\$2\.00 \/ \$9\.00 \/ \$0\.05/);
  assert.doesNotMatch(flat, /长档|短档|1\.25×/);
  assert.doesNotMatch(priceRow("flat", {}, catalog, standards), /class="long-rates" open/);
  assert.doesNotMatch(priceGuide(inherited, env, standards, { ...pricing, url: "javascript:alert(1)" }), /javascript:/);
});

test("unpublished cache reads show the estimation rule, and call provenance uses its original date", () => {
  const config = { ...inherited, model: "pro" };
  const rates = { input: "30", output: "180", long_threshold: 272000, long_input: "60", long_output: "270" };
  const preview = priceGuide(config, catalog, { pro: rates }, pricing);
  assert.match(preview, /\$30\.00 \/ \$180\.00 \/ 按输入价估算/);
  assert.match(preview, /\$60\.00 \/ \$270\.00 \/ 按输入价估算/);
  const quote = { price_source: "standard", price_url: pricing.url, price_checked_on: "2025-01-02" };
  assert.match(quoteOrigin(quote), /2025-01-02/);
  assert.doesNotMatch(quoteOrigin({ ...quote, price_source: "custom" }), /官方价格|2025-01-02/);
  assert.match(quoteOrigin({ price_source: null }), /未记录/);
});

test("legacy defaults match decimal amounts exactly without overwriting custom quotes", () => {
  const choice = { ...inherited, model: sol };
  for (const rates of [
    { input: "2e0", output: "10.00" },
    { input: "02.00", output: "1e1", cached_input: ".10" },
  ]) {
    const data = priceForm([[sol, rates]]);
    const preview = priceGuide(choice, catalog, standards, pricing, data);
    assert.match(preview, /自动匹配/);
    assert.match(preview, /长档.*\$4\.00 \/ \$15\.00 \/ \$0\.20/);
    assert.deepEqual(readConfig(data, [], standards, catalog).prices_per_million, { [sol]: rates });
    assert.doesNotMatch(priceRow(sol, rates, catalog, standards), /class="long-rates" open/);
  }
  const override = { ...standard, input: "2.25", long_output: "16" };
  const data = priceForm([[sol, override]]);
  const preview = priceGuide(choice, catalog, standards, pricing, data);
  assert.match(preview, /自定义单价/);
  assert.match(preview, /\$2\.25 \/ \$10\.00 \/ \$0\.10/);
  assert.match(preview, /\$4\.00 \/ \$16\.00 \/ \$0\.20/);
  assert.deepEqual(readConfig(data, [], standards, catalog).prices_per_million, { [sol]: override });
  assert.match(
    priceGuide(
      { ...choice, prices_per_million: { [sol]: { input: "2.1", output: "10" } } },
      catalog,
      standards,
      pricing
    ),
    /请补齐长档/
  );
  const switched = priceGuide({ ...choice, model: astra }, catalog, standards, pricing, data);
  assert.doesNotMatch(switched, /\$2\.25|自定义单价/);
  assert.match(switched, /\$8\.00 \/ \$40\.00/);
});

test("inactive legacy rates can keep exact CLI decimals, but active models including inherited reviewers need both tiers", () => {
  const legacy = { input: "2e-1", output: "1", cached_input: ".20" };
  const data = priceForm([[sol, legacy]]);
  data.set("model", "writer");
  data.set("max_calls", "42");
  const result = readConfig(data, [], standards, catalog);
  assert.equal(result.budget.max_calls, 42);
  assert.deepEqual(result.prices_per_million[sol], legacy);
  const row = priceRow(sol, legacy, catalog, standards);
  assert.match(row, /name="price.input"[^>]*value="2e-1"/);
  assert.match(row, /name="price.cached_input"[^>]*value="\.20"/);
  assert.doesNotMatch(row, /pattern=/);
  const reviewEnv = { ...catalog, defaults: { ...catalog.defaults, review_model: sol } };
  assert.throws(() => readConfig(data, [], standards, reviewEnv), /长档/);
  data.set("review_model", "reader");
  assert.deepEqual(readConfig(data, [], standards, reviewEnv).prices_per_million[sol], legacy);
  data.set("price.long_input", "4");
  assert.throws(() => readConfig(data, [], standards, catalog), /长档/);
  data.set("price.long_output", "10");
  data.set("price.long_threshold", "300000");
  assert.equal(readConfig(data, [], standards, catalog).prices_per_million[sol].long_threshold, 300000);
  data.set("review_model", sol);
  assert.throws(() => readConfig(data, [], standards, catalog), /272,000/);
  data.set("model", "");
  data.set("review_model", "");
  assert.throws(
    () => readConfig(data, [], standards, { ...catalog, defaults: { ...inherited, model: sol } }),
    /272,000/
  );
});

test("historical cache writes are missing, recorded zeros are zero and mixed ledgers are labeled", () => {
  const legacy = { cached_input_tokens: 3 };
  assert.match(cacheDetails(legacy), /缓存写入.*未记录/);
  assert.doesNotMatch(cacheDetails(legacy), /0 tokens/);
  assert.match(cacheDetails({ ...legacy, cache_write_tokens: 0 }), /缓存写入.*0 tokens/);
  assert.match(
    cacheDetails({ ...legacy, cache_write_tokens: 5, cache_write_30m_tokens: 3, cache_write_12h_tokens: 2 }),
    /缓存写入.*5 tokens.*30 分钟 3 tokens.*12 小时 2 tokens/
  );
  const by_role = { write: { calls: 1, cached_input_tokens: 3 } };
  const ledger = {
    status: { usage: { by_role }, budget: {} },
    calls: [{ role: "write", usage: legacy, cost_nano: 0 }],
  };
  assert.match(usage(ledger), /<td>3<\/td><td>未记录<\/td>/);
  by_role.write.cache_write_tokens = 6;
  assert.match(usage(ledger), /6<small>部分未记录/);
});

test("launch shows threshold inclusivity and cache prices, and the ledger separates billed and reserved tiers", () => {
  const m = {
    path: "/fixture",
    status: { revision: 1, usage: { by_role: {}, calls: 0 }, budget: { max_usd: "5", max_calls: 2, max_tokens: 200 } },
    calls: [],
  };
  const html = confirmation(m, {
    options: { action: "probe" },
    usage: {},
    models: { write: { model: sol, price_source: "standard" } },
    pricing,
    config: { budget: m.status.budget, prices_per_million: standards },
  });
  assert.match(html, /Standard · 自动匹配/);
  assert.match(html, /短档 ≤ 272,000.*\$2\.00 \/ \$10\.00 \/ \$0\.10/);
  assert.match(html, /长档 &gt; 272,000.*\$4\.00 \/ \$15\.00 \/ \$0\.20/);
  assert.match(html, /30 分钟.*1\.25×.*12 小时.*2\.5×/);
  assert.match(usage(m), /\$0\.00 \/ \$5\.00/);
  assert.doesNotMatch(usage(m), /NaN|调用账本/);
  m.status.usage.by_role = { write: { calls: 1, cached_input_tokens: 1200, cache_write_tokens: 3300 } };
  m.calls = [
    { price_tier: "short", reserved_price_tier: "long", cost_nano: 0, usage: { total_tokens: 5000 } },
    { price_tier: null, reserved_price_tier: "flat", reserved_nano: 1000000, reserved_tokens: 200 },
  ];
  const rendered = usage(m);
  assert.match(rendered, /缓存读取.*缓存写入/);
  assert.match(rendered, /1,200.*3,300/);
  assert.match(rendered, /短档<small>预留 · 长档/);
  assert.match(rendered, /待确认<small>预留 · 统一单价/);
});

test("ledger attaches the provider to each receipt and avoids assigning an API dollar price to Codex", () => {
  const receipt = {
    id: 128,
    provider: "codex",
    role: "write",
    status: "ok",
    model: "reader",
    revision: 147,
    cost_nano: 0,
    usage: { input_tokens: 100, output_tokens: 20, total_tokens: 120, cached_input_tokens: 30 },
  };
  const sheet = costBreakdown(receipt);
  assert.match(sheet, /Codex 订阅[^]*100 输入 \+ 20 输出 = 120 tokens/);
  assert.doesNotMatch(sheet, /\$|复算|计价档/);
  assert.equal(quoteOrigin(receipt), "");
  const pending = costBreakdown({ ...receipt, usage: null, cost_nano: null, reserved_tokens: 150 });
  assert.match(pending, /预留 150 tokens/);
  const api = {
    id: 127,
    role: "write",
    status: "ok",
    cost_nano: 300000000,
    price_tier: "long",
    usage: { total_tokens: 100 },
  };
  const html = usage({
    config: { provider: "codex" },
    status: {
      budget: { max_usd: "50", max_tokens: 1000, max_calls: 500 },
      usage: { calls: 2, codex_calls: 1, total_tokens: 220, estimated_usd: "0.30", by_role: {} },
    },
    calls: [api, receipt],
    activity: {},
  });
  assert.match(html, /API 历史估算[^]*\$0.30[^]*1 次 · 与 API 共用/);
  assert.match(html, /R147 · Codex 订阅[^]*订阅额度[^]*OpenAI API[^]*长档[^]*\$0.3/);
  assert.doesNotMatch(html, /\$50|NaN|\$0.00/);
});

// R11, call #1. A historical receipt has a complete token split, but its
// write rates are reconstructed by the backend using the original policy.
const receipt = {
  cost_nano: 374774000,
  price_tier: "short",
  reserved_price_tier: "long",
  rates: {
    ...standards[astra],
    cache_write_30m: "10",
    cache_write_12h: "20",
    long_cache_write_30m: "20",
    long_cache_write_12h: "40",
  },
  usage: {
    input_tokens: 12118,
    cached_input_tokens: 0,
    cache_write_tokens: 12115,
    cache_write_30m_tokens: 12115,
    cache_write_12h_tokens: 0,
    output_tokens: 6340,
    reasoning_tokens: 40,
    total_tokens: 18458,
  },
  cost_breakdown: {
    status: "verified",
    basis: "legacy",
    message: "",
    recorded_usd: "0.374774",
    derived_rates: ["cache_write_30m", "cache_write_12h", "long_cache_write_30m", "long_cache_write_12h"],
    calculated_usd: "0.374774",
    subtotal_usd: "0.374774",
    items: [
      { key: "input", tokens: 3, rate: "8", usd: "0.000024" },
      { key: "cached_input", tokens: 0, rate: "0.40", usd: "0" },
      { key: "cache_write_30m", tokens: 12115, rate: "10", usd: "0.12115" },
      { key: "cache_write_12h", tokens: 0, rate: "20", usd: "0" },
      { key: "output", tokens: 6340, rate: "40", usd: "0.2536" },
    ],
  },
};
test("R11 #1 explains all five amounts, the short-tier decision and the legacy basis", () => {
  const html = costBreakdown(receipt);
  assert.match(html, /原记账额（美元）<strong>\$0\.374774/);
  assert.match(html, /与记账额一致/);
  assert.match(html, /旧记录按调用当时的计价规则推导/);
  assert.match(html, /30 分钟和 12 小时分别为同档普通输入价的 1\.25 倍和 2\.5 倍/);
  assert.match(html, /输入共 12,118 tokens ≤ 272,000.*短档/);
  assert.match(html, /12,118 − 0 − 12,115 − 0 = 3 tokens/);
  assert.match(html, /12,118 输入 \+ 6,340 输出 = 18,458 tokens/);
  assert.match(html, /输出 6,340 tokens 已含 40 个推理 tokens/);
  assert.equal(html.match(/<li>/g).length, 5);
  assert.match(html, /3 × 8 ÷ 1,000,000.*\$0\.000024/);
  assert.match(html, /0 × 0\.40 ÷ 1,000,000.*\$0/);
  assert.match(html, /12,115 × 10 ÷ 1,000,000.*\$0\.12115/);
  assert.match(html, /0 × 20 ÷ 1,000,000.*\$0/);
  assert.match(html, /6,340 × 40 ÷ 1,000,000.*\$0\.2536/);
  assert.match(html, /分项合计（未取整）.*\$0\.374774/);
  assert.match(html, /短档 ≤ 272,000 · 本次/);
  assert.match(html, /长档 &gt; 272,000/);
  assert.match(html, /缓存写入 · 12 小时<\/th>.*\$20<\/td><td>\$40/);
  assert.doesNotMatch(html, /NaN|undefined/);
});

test("ledger keeps exact decimal strings, marks mismatches, escapes server text and preserves the original amount", () => {
  const b = {
    ...receipt.cost_breakdown,
    status: "mismatch",
    basis: "snapshot",
    message: "warning <script>unsafe</script>",
    subtotal_usd: "0.374774000000000001",
    calculated_usd: "0.374774001",
    items: receipt.cost_breakdown.items.map(item =>
      item.key === "input" ? { ...item, usd: "0.000024000000000001" } : item
    ),
  };
  const call = { ...receipt, cost_breakdown: b };
  const html = costBreakdown(call);
  assert.match(html, /class="cost-summary mismatch" role="alert"/);
  assert.match(html, /原记账额（美元）<strong>\$0\.374774<\/strong>/);
  assert.match(html, /复算不一致/);
  assert.match(html, /\$0\.000024000000000001/);
  assert.match(html, /\$0\.374774000000000001/);
  assert.match(html, /复算金额.*\$0\.374774001/);
  assert.match(html, /warning &lt;script&gt;/);
  assert.doesNotMatch(html, /<script>|旧记录按/);
  const ledger = usage({ status: { usage: { by_role: {} }, budget: {} }, calls: [call] });
  assert.match(ledger, /\$0\.374774<small class="cost-warning">复算不一致/);
  assert.doesNotMatch(ledger, /\$0\.374774001/);
});

test("missing writes do not fabricate charges, and pending calls show only the exact reservation", () => {
  const torn = costBreakdown({ rates: { input: "8", long_input: "16" }, cost_nano: 100 });
  assert.match(torn, /分档阈值缺失或无效/);
  assert.doesNotMatch(torn, /统一单价/);
  const previous = costBreakdown({
    cost_breakdown: {
      status: "unavailable",
      basis: "unknown",
      items: [],
      recorded_usd: "1.029",
      message: "缺少当时的写入记录",
    },
    usage: { input_tokens: 500, cached_input_tokens: 20 },
  });
  assert.match(previous, /无法完整复算/);
  assert.match(previous, /缺少当时的写入记录/);
  assert.match(previous, /缓存写入.*未记录/);
  assert.match(previous, /\$1\.029/);
  assert.doesNotMatch(previous, /cost-lines|\$0|分项合计/);
  const pending = costBreakdown({
    reserved_usd: "0.123456789",
    reserved_tokens: 123456,
    reserved_price_tier: "long",
    cost_breakdown: { status: "pending", basis: "snapshot", items: [], recorded_usd: null },
  });
  assert.match(pending, /预留金额（美元）<strong>\$0\.123456789/);
  assert.match(pending, /预留 123,456 tokens.*长档/);
  assert.doesNotMatch(pending, /分项合计|原记账额|普通输入|未记录/);
});

test("the long tier and unavailable write unit prices are displayed from the call's own quote", () => {
  const rates = {
    ...standards[astra],
    cache_write_30m: null,
    cache_write_12h: null,
    long_cache_write_30m: null,
    long_cache_write_12h: null,
  };
  const items = receipt.cost_breakdown.items.map(({ key }) => {
    const rate = rates["long_" + key];
    return { key, rate, tokens: key === "input" ? 272001 : 0, usd: key === "input" ? "4.352016" : "0" };
  });
  const call = {
    price_tier: "long",
    reserved_price_tier: "long",
    rates,
    usage: { input_tokens: 272001, output_tokens: 0, reasoning_tokens: 0 },
    cost_breakdown: {
      status: "verified",
      basis: "snapshot",
      recorded_usd: "4.352016",
      calculated_usd: "4.352016",
      subtotal_usd: "4.352016",
      items,
    },
  };
  const html = costBreakdown(call);
  assert.match(html, /长档 &gt; 272,000 · 本次/);
  assert.match(html, /272,001 × 16 ÷ 1,000,000.*= \$4\.352016/);
  assert.match(html, /0 tokens · 无对应单价/);
  assert.equal(html.match(/无写入报价/g).length, 4);
  assert.doesNotMatch(html, /× null|未记录|× undefined/);
});

const payload = '"></textarea><img src=x onerror=alert(1)><script>foo()</script>';
const b = {
  topic: payload,
  goal: payload,
  background: payload,
  assumptions: { one: payload },
  constraints: [payload],
  definitions: {},
  cases: {},
  missing: [],
  preferences: payload,
  target_tex: "",
  notation: {},
  applied: false,
};
test("the model fragment can be locked independently on creation and import", () => {
  assert.match(newPage({ defaults: b }), /name="model_tex"[^>]*value=""/);
  const imported = briefFields({ ...b, model_tex: "f(t,x,u)" + payload });
  assert.match(imported, /name="model_tex"[^>]*value="f\(t,x,u\)&quot;/);
  assert.doesNotMatch(imported, /<script>|<img src=x/);
  const form = new FormData();
  form.set("topic", "T");
  form.set("goal", "G");
  form.set("model_tex", "f(t,x,u)");
  assert.equal(readBrief(form).target_tex, "");
  assert.equal(readBrief(form).model_tex, "f(t,x,u)");
});

test("new model locks reject prose while unchanged legacy inputs remain editable without automatic conversion", () => {
  const form = new FormData();
  form.set("topic", "Model");
  form.set("goal", "Retain both periods.");
  const legacy = "考虑非线性项为 f(t,x,u) 其中关于t x 均为周期的";
  for (const text of [
    legacy,
    "Consider f(t,x,u) periodic in space and time",
    "f(t,x,u) is periodic",
    String.raw`f(u)\text{periodic}`,
    "$f(u)$",
    String.raw`\[f(u)\]`,
    "x".repeat(501),
  ]) {
    form.set("model_tex", text);
    assert.throws(() => readBrief(form), /研究约束/);
  }
  for (const text of [
    "u_t=J*u-u+f(t,x,u)",
    String.raw`\partial_t u=K(x-y)-\mathrm{d}u`,
    String.raw`C_{\mathrm{periodic}}`,
    "x+y",
  ]) {
    form.set("model_tex", text);
    assert.equal(readBrief(form).model_tex, text);
  }
  form.set("model_tex", legacy);
  const checkpoint = { ...b, model_tex: legacy };
  form.set("preferences", "Short proofs");
  const saved = readBrief(form, checkpoint);
  assert.equal(saved.model_tex, legacy);
  assert.equal(saved.preferences, "Short proofs");
  form.set("model_tex", legacy + "，新增条件");
  assert.throws(() => readBrief(form, checkpoint), /研究约束/);
  form.set("model_tex", "f(t,x,u)");
  assert.ok(scopeChanged(readBrief(form, checkpoint), saved));
  assert.equal(checkpoint.model_tex, legacy);
});

test("legacy locks show the server-identified formula without altering the author's original condition", () => {
  const m = evidencePage();
  const legacy = "考虑非线性项为 f(t,x,u) 其中关于t x 均为周期的";
  m.brief = m.state.brief = { ...b, model_tex: legacy };
  Object.assign(m, { errors: [], path: "/tmp", config: {}, doctor: { checks: { model_tex: "f(t,x,u)" } } });
  Object.assign(m.state, { claims: {}, reviews: [] });
  const edit = () => desk(m, "brief", {});
  assert.ok(edit().includes('name="model_tex"') && edit().includes('value="' + legacy + '"'));
  assert.match(edit(), /原文作为研究条件保留[^]*锁定公式[^]*f\(t,x,u\)/);
  assert.match(launchForm(m), /旧版模型锁[^]*锁定公式/);
  m.doctor.checks.model_tex = "";
  assert.match(edit(), /无法明确分离公式[^]*研究约束/);
  assert.doesNotMatch(edit(), /无需修改课题/);
  m.doctor.checks.model_tex = legacy;
  assert.doesNotMatch(edit(), /旧版模型锁/);
});

test("periodic corrections require an explicit preview and preserve the author's other inputs", () => {
  const before = {
    ...b,
    topic: "pilot",
    goal: "Author's question",
    model_tex: "f(u)",
    target_tex: "$f(u)$",
    definitions: { PeriodicModel: "old definition", Speed: "author speed" },
    cases: { reaction: "old reaction requirement", zero: "old zero speed requirement" },
    constraints: ["private", "模型参考仅作背景"],
    missing: ["术语"],
    preferences: "mine",
  };
  const template = {
    ...b,
    topic: "pilot",
    model_tex: "u_t=J*u-u+f(t,x,u)",
    definitions: { PeriodicModel: "periodic " + payload },
    cases: { reaction: "check both periods", genuine: "check both variables" },
    constraints: ["模型参考仅作背景", "自治反例可否定全称命题", "时空周期模型 " + payload, "unrelated"],
  };
  const m = evidencePage();
  Object.assign(m, { brief: before, path: "/tmp/demo", errors: [] });
  Object.assign(m.state, { brief: before, claims: {}, reviews: [] });
  const snapshot = structuredClone(m);
  const view = template => desk(m, "brief", { template });
  assert.doesNotMatch(view(undefined), /preview-model/);
  assert.doesNotMatch(view({ ...template, topic: "other" }), /preview-model/);
  assert.doesNotMatch(view({ ...template, model_tex: undefined }), /preview-model/);
  const page = view(template);
  assert.match(page, /data-action="preview-model"/);
  assert.match(page, /name="model_tex"[^>]*value="f\(u\)"/);
  assert.doesNotMatch(page, /check both periods|u_t=J/);
  const draft = periodicDraft(before, template);
  assert.deepEqual(draft, {
    ...before,
    model_tex: template.model_tex,
    definitions: { ...before.definitions, ...template.definitions },
    cases: {
      ...before.cases,
      reaction: "old reaction requirement\ncheck both periods",
      genuine: "check both variables",
    },
    constraints: [...before.constraints, "自治反例可否定全称命题", "时空周期模型 " + payload],
  });
  assert.deepEqual(periodicDraft(draft, template), draft);
  assert.ok(scopeChanged(draft, before));
  const preview = periodicPreview(before, draft);
  assert.match(preview, /当前锁定的主模型片段[^]*f\(u\)[^]*拟锁定的主模型片段[^]*f\(t,x,u\)/);
  assert.match(preview, /已锁定的目标陈述[^]*\$f\(u\)\$/);
  assert.match(preview, /原目标陈述缺少新模型片段/);
  assert.match(preview, /old definition[^]*periodic[^]*old reaction requirement[^]*check both periods/);
  assert.match(preview, /单列真正时空周期情形[^]*check both variables[^]*自治反例可否定全称命题/);
  assert.match(preview, /旧路线、命题与审稿结论不再沿用/);
  assert.match(preview, /data-action="apply-model"/);
  assert.doesNotMatch(preview, /<script>|<img src=x|type="submit"|data-action="run"/);
  assert.deepEqual(m, snapshot);
  m.brief = m.state.brief = draft;
  assert.doesNotMatch(view(template), /preview-model/);
});

test("no auto-selected workspace or implied permission, even for uploaded metadata", () => {
  const fresh = newPage({ defaults: b });
  assert.match(fresh, /新建子目录/);
  assert.match(fresh, /指定工作目录/);
  assert.match(fresh, /导入问题文件/);
  assert.match(fresh, /name="refs" type="file" multiple/);
  assert.match(fresh, /ref\//);
  assert.match(fresh, /name="path"[^>]*value=""/);
  assert.doesNotMatch(fresh, /\.research\/nonlocal|data-action="run"/);
  assert.match(openPage(), /已有课题目录/);
  assert.doesNotMatch(sourceDialog(), /name="allow_api" checked/);
  const cards = [
    home({ recent: [{ topic: payload, path: payload, id: "abcdef" }] }),
    sourceDialog({ title: payload }),
    briefFields(b),
    recordDiff("+" + payload),
    fresh,
  ];
  for (const html of cards) assert.doesNotMatch(html, /<script>|<img src=x/);
});

test("reference selection keeps different drafts, skips exact duplicates and checks limits before creation", async () => {
  const draft = new File(["v1"], "draft.tex");
  const revision = new File(["v2"], "draft.tex");
  const picked = await mergeRefs([draft], [new File(["v1"], "draft.tex"), revision]);
  assert.deepEqual(picked, [draft, revision]);
  const mib = 1024 ** 2,
    file = (name, size) => ({ name, size });
  await assert.rejects(mergeRefs(picked, [file("x", 0)]), /为空/);
  await assert.rejects(mergeRefs(picked, [file("x", 32 * mib + 1)]), /32 MiB/);
  const full = await mergeRefs([], [file("a.bin", 32 * mib), file("b.bin", 32 * mib)]);
  await assert.rejects(mergeRefs(full, [draft]), /合计/);
  await assert.rejects(mergeRefs([], Array(65).fill(draft)), /64 个/);
  assert.equal(picked.length, 2);
  assert.match(pendingRefs(full), /64.0 MiB/);
  assert.equal(pendingRefs([]), "");
});

test("only link registration requires bibliographic fields", () => {
  const link = sourceDialog(null, true);
  const local = sourceDialog();
  const edit = sourceDialog({ id: "Local1", filename: payload, original: "file.pdf" });
  for (const name of ["id", "title", "authors", "version", "year"]) {
    const required = new RegExp('name="' + name + '" required');
    assert.match(link, required);
    assert.doesNotMatch(local + edit, required);
  }
  assert.doesNotMatch(link, /name="source-file"/);
  assert.match(local, /name="source-file"/);
  assert.match(local, /手稿未注明年份时请留空/);
  assert.doesNotMatch(link, /未注明年份时请留空/);
  assert.match(local, /<details\s*><summary>书目信息（选填）<\/summary>/);
  assert.doesNotMatch(edit + local, /name="allow_api" checked|<script>|<img src=x/);
});

test("source purpose is optional, independent of original requirements and API permission", () => {
  const data = new FormData();
  data.set("purpose", "");
  assert.deepEqual(readSource(data), { allow_api: false, required: false });
  for (const dialog of [sourceDialog(), sourceDialog(null, true), sourceDialog({ id: "Legacy" })]) {
    assert.match(options(dialog, "purpose"), /value="" selected/);
    assert.match(dialog, /不会要求逐条核查/);
    assert.doesNotMatch(dialog, /name="purpose" required/);
  }
  assert.match(options(sourceDialog({ id: "Legacy" }, false, "model"), "purpose"), /自动（当前为模型参考 · 不可引用）/);
  for (const purpose of ["model", "reference"]) {
    data.set("purpose", purpose);
    assert.deepEqual(readSource(data), { purpose, allow_api: false, required: false });
    assert.match(
      options(sourceDialog({ id: "Doc", purpose }), "purpose"),
      new RegExp('value="' + purpose + '" selected')
    );
  }
  data.set("required", "on");
  data.set("id", "Doc");
  const edit = readSource(data, true);
  assert.equal(edit.purpose, "reference");
  assert.equal(edit.required, true);
  assert.equal(edit.allow_api, false);
  assert.equal(edit.id, "Doc");
});

test("settings default to on-demand reading and warn before opting into exhaustive reviews", () => {
  const data = priceForm([]);
  const m = evidencePage();
  m.doctor = { checks: { credentials: "ok" } };
  m.config = readConfig(data, []);
  assert.equal(m.config.literature_mode, "on_demand");
  delete m.config.literature_mode;
  const legacy = settingsPage(m, [], { catalog });
  assert.match(options(legacy, "literature_mode"), /value="on_demand" selected/);
  assert.doesNotMatch(options(legacy, "literature_mode"), /value="exhaustive" selected/);
  assert.match(legacy, /逐条核对候选证据.*大量步骤和 API 额度/);
  data.set("literature_mode", "exhaustive");
  m.config = readConfig(data, []);
  assert.equal(m.config.literature_mode, "exhaustive");
  assert.match(options(settingsPage(m, [], { catalog }), "literature_mode"), /value="exhaustive" selected/);
});

test("local copies are escaped, downloadable by index and shown once when already imported", () => {
  const refs = [
    { name: payload + ".txt", size: 300, sha256: "a" },
    { name: "notes.bib", size: 340, sha256: "b" },
    { name: "large.md", size: 2 * 1024 ** 2, sha256: "c" },
    { name: "paper.PDF", size: 100, sha256: "d", error: "无法提取" + payload },
  ];
  const m = {
    id: "abc",
    status: { revision: 3 },
    activity: { active: false },
    engine: "v",
    stamp: "s",
    state: { engine: "v", sources: {}, evidence: {}, searches: [], literature: [] },
  };
  assert.doesNotMatch(sourcesPage(m), /本机参考文件/);
  m.state.refs = refs;
  const page = sourcesPage(m);
  assert.match(page, /artifact\/3\/ref\/0/);
  assert.match(page, /download="notes.bib"/);
  assert.match(page, /data-action="source-ref" data-id="0"/);
  assert.match(page, /data-action="source-ref" data-id="3"/);
  assert.doesNotMatch(page, /data-action="source-ref" data-id="[12]"/);
  assert.match(page, /无法提取/);
  assert.match(page, /重新提取/);
  m.state.sources = {
    Local1: {
      id: "Local1",
      filename: refs[0].name,
      title: "",
      origin: "local",
      original: "file.txt",
      files: { "file.txt": "a" },
      access: "full_text",
      allow_api: false,
    },
  };
  const saved = sourcesPage(m);
  assert.match(saved, /书目待核对/);
  assert.match(saved, /仅本机/);
  assert.match(saved, /data-action="pages" data-id="Local1"/);
  assert.doesNotMatch(saved, /data-action="source-ref" data-id="0"/);
  assert.equal(saved.match(/artifact\/3\/ref\/0/g).length, 1);
  assert.doesNotMatch(pendingRefs(refs) + page + saved, /<script>|<img src=x|undefined/);
  refs.push({ name: "another.txt", size: 300, sha256: "a" });
  m.state.literature = [{ part: "Local1.1", pages: [], summary: "", bibliography: { error: "无法确认题名" } }];
  const aliases = sourcesPage(m);
  assert.match(aliases, /无法确认题名/);
  assert.match(aliases, /相同内容的本机副本 · 2/);
  assert.match(aliases, /download="another.txt"/);
  assert.doesNotMatch(aliases, /data-action="source-ref" data-id="4"/);
  Object.assign(m.state.sources.Local1, {
    authors: "Example",
    title: "Synthetic",
    year: "2020",
    version: "Local copy SHA-256 123",
    metadata_receipt: { reading_call: 5, review_call: 8, version_source: "local_digest" },
  });
  const checked = sourcesPage(m);
  assert.match(checked, /版本按本机副本标识/);
  assert.doesNotMatch(checked, /无法确认题名|书目待核对/);
  assert.match(checked, /独立核对 #8/);
  m.activity.active = true;
  assert.match(sourcesPage(m), /data-action="source-ref"[^>]*disabled/);
});

function claim(id, deps = [], uses = []) {
  return { id, kind: "lemma", statement: payload, depends_on: deps, cases: [], uses, inputs: ["A"], status: "pending" };
}
test("a shared prerequisite is drawn once, cycles and missing dependencies fail closed", () => {
  const s = {
    evidence: { A: { status: "verified" } },
    claims: { T: claim("T", ["X", "Y"]), X: claim("X", ["A"]), Y: claim("Y", ["A"]), A: claim("A", [], [{ id: "A" }]) },
  };
  const layout = dependencyLayout(s);
  assert.equal(layout.nodes.length, 6);
  assert.deepEqual(
    layout.nodes.map(n => n.id),
    ["i-A", "e-A", "c-A", "c-X", "c-Y", "c-T"]
  );
  assert.ok(layout.edges.every(([from, to]) => from.x < to.x));
  assert.equal(layout.edges.length, 9);
  assert.doesNotMatch(claimView({ activity: { active: false }, state: s }, s.claims.A), /<script>|<img src=x/);
  s.claims.A.depends_on = ["T"];
  assert.equal(dependencyLayout(s), null);
  s.claims.A.depends_on = ["unknown"];
  assert.equal(dependencyLayout(s), null);
});

function evidencePage(...rows) {
  const evidence = Object.fromEntries(rows.map(row => [row.id, row]));
  return {
    id: "test",
    status: { revision: 11 },
    engine: "v",
    stamp: "s",
    activity: { active: false },
    state: {
      engine: "v",
      sources: { S: { id: "S", title: "Example", original: "x", files: { x: "d" } } },
      evidence,
      searches: [],
      literature: [],
    },
  };
}

test("prior-work review is separate from mathematical approval, with exact source and article evidence", () => {
  const m = evidencePage({ id: "E3", source: "S", status: "verified", page: "pdf:4", locator: "Definition 1.2" });
  m.calls = [];
  const claim = {
    id: "Main",
    kind: "target",
    status: "reviewed",
    statement: "Even.",
    uses: [],
    receipt: { call: 8 },
    prior: { call: 9 },
  };
  const scope = {
    references: 2,
    originals: 1,
    public: [{ provider: "arxiv", query: payload, count: 2 }],
    terms: { result: ["even"], method: ["factor"] },
    entries: [{ id: "S", background: ["pdf:4"], matches: [{ page: "pdf:9" }] }],
  };
  const credit = { id: "E3", kind: "method", step: payload, distinction: "Equal arguments only." };
  const audit = {
    decision: "clear",
    result: "unmatched",
    method: "adapted",
    result_basis: "Only for different inputs.",
    method_basis: payload,
    credits: [credit],
    comparisons: [{ id: "S", assessment: "credit", reason: "Same proof." }],
    reason: "Review completed.",
  };
  const row = { claim: "Main", call: 9, revision: 12, audit, scope };
  const old = { ...row, call: 7, audit: { ...audit, decision: "lookup", source: "S", query: "factor" } };
  const mathematical = {
    role: "paper_review",
    revision: 15,
    call: 12,
    audit: {
      decision: "clear",
      checks: { citations: "ok" },
      sources: [{ id: "E3", reason: "Correct." }],
      inspected: [],
      cases: [],
      findings: [],
      attributions: [
        { claim: "Main", ...credit, passage: payload, assessment: "accurate", reason: "Cited in the proof." },
      ],
    },
  };
  Object.assign(m.state, {
    brief: {},
    target: "Main",
    stage: "prior_review",
    claims: { Main: claim },
    prior_reviews: [old, row],
    prior_lookups: [{ claim: "Main", call: 7, status: "verified", ids: ["E3"], source: "S", query: "factor" }],
    reviews: [mathematical],
  });
  const html = reviewsPage(m);
  assert.equal(currentStage(m.state, {}), "文献溯源 · 1 / 1");
  assert.match(html, /文献溯源 · 1 \/ 1[^]*已核查 · 所查范围内未见对应 \/ 借鉴方法/);
  assert.match(html, /借用位置[^]*沿用内容与差异[^]*Equal arguments only/);
  assert.match(html, /data-action="evidence" data-id="E3"[^]*S · pdf:4 · Definition 1.2/);
  assert.match(html, /公开检索[^]*arxiv[^]*pdf:4、pdf:9/);
  assert.match(html, /补查结果[^]*已核实原文 · E3/);
  assert.match(html, /逐处署引核对 · 1[^]*署引已核对[^]*稿件原句[^]*&lt;script&gt;/);
  assert.doesNotMatch(html, /<script>|<img src=x/);
  assert.match(claimView(m, claim), /已核查结果和思路 · 署引 1 项[^]*署引依据[^]*查看溯源/);
  m.status.status = "conflict";
  assert.match(reviewsPage(m), /文献溯源 · 0 \/ 1[^]*仅供历史对照/);
  assert.doesNotMatch(reviewsPage(m), /data-action="evidence"|已核查 · 所查范围内未见对应/);
  delete m.status.status;
  delete claim.prior;
  row.blocked = "缺少借鉴说明" + payload;
  m.state.stage = "prior_source_review";
  assert.match(currentStage(m.state, {}), /独立核实出处 · Main · S · factor/);
  const blocked = reviewsPage(m);
  assert.match(blocked, /尚未完成溯源的命题有 Main[^]*Main · 未通过[^]*缺少借鉴说明/);
  assert.doesNotMatch(blocked, /<script>|<img src=x|data-action="evidence"/);
  assert.match(claimView(m, claim), /文献溯源[^]*尚未核实/);
});

test("restored local continuation shows both page numbers and keeps the source classification visible", () => {
  const m = evidencePage({
    id: "E1",
    source: "S",
    status: "verified",
    relation: "related",
    proposed_relation: "direct",
    page: "pdf:10",
    locator: "Definition 1.2",
    quote: "the convention applies",
    review: { identity: "match", relation: "related", definition: "continued" },
  });
  m.calls = [];
  Object.assign(m.state, {
    stage: "needs_input",
    open: [{ stage: "prior_review", cause: "need_source" }],
    claims: { T: { id: "T" } },
    reviews: [],
    prior_reviews: [
      {
        claim: "T",
        call: 8,
        revision: 23,
        audit: {
          result: "elementary",
          method: "adapted",
          decision: "need_source",
          credits: [],
          comparisons: [],
          reason: "Old stop",
          result_basis: "Elementary",
          method_basis: "Translation",
        },
        scope: { entries: [], public: [], terms: { result: [], method: [] }, originals: 1, references: 1 },
      },
    ],
    prior_lookups: [
      {
        claim: "T",
        call: 8,
        query: "pdf:10",
        source: "S",
        status: "pending",
        ids: [],
        followup_of: 4,
        windows: { "pdf:10": {}, "pdf:9": {} },
      },
    ],
  });
  assert.match(upgradeNotice(m.state), /相邻页/);
  m.state.stage = "prior_lookup";
  assert.match(currentStage(m.state, {}), /本机跨页续读 · T · S · pdf:9、pdf:10/);
  assert.match(reviewsPage(m), /本机跨页续读[^]*接补查 #4[^]*pdf:9、pdf:10[^]*等待查找/);
  assert.doesNotMatch(reviewsPage(m), /待补原文/);
  const source = sourcesPage(m);
  assert.match(source, /研读初判[^]*可直接引用[^]*仅作对照[^]*仅供定义署引/);
});

test("a legacy green check with no sources is clearly marked and cannot certify an old delivery", () => {
  const m = evidencePage();
  m.calls = [];
  const audit = { decision: "clear", checks: { citations: "ok" }, findings: [], sources: [], cases: [], inspected: [] };
  Object.assign(m.state, {
    reviews: [{ role: "referee", audit, call: 1 }],
    claims: { T: { id: "T", status: "reviewed" } },
    stage: "paper_review",
    goal_status: "reviewed",
    paper: { kind: "draft", part: "body", digest: "hist", math: { audit } },
  });
  assert.match(reviewsPage(m), /文献溯源 · 0 \/ 1[^]*旧记录 · 未核查出处/);
  assert.doesNotMatch(reviewsPage(m), /引用 ✓/);
  assert.match(upgradeNotice(m.state), /逐条核查已有结果与证明思路/);
  m.state.legacy_delivery = "old";
  m.state.paper.part = "article";
  m.status.delivery = "old";
  m.status.status = "awaiting_acceptance";
  assert.match(paperPage(m), /旧版交付稿[^]*没有逐条文献溯源记录[^]*补查文献并重新组稿/);
  assert.doesNotMatch(paperPage(m), /data-action="accept"/);
});

test("review cards distinguish model scope from the overall verdict and retain legacy decisions", () => {
  const audit = { decision: "clear", checks: { scope: "ok" }, findings: [], inspected: [], sources: [], cases: [] };
  const render = (model_check, blocked, role = "referee") => {
    const row = { revision: 11, role, blocked, call: 13, audit: { ...audit, model_check } };
    return reviewsPage({ state: { reviews: [row], evidence: {} }, calls: [] });
  };
  const legacy = render();
  assert.match(legacy, />通过<\/span>/);
  assert.doesNotMatch(legacy, /主模型与适用范围|模型核查依据/);
  const full = render({ result: "matches", basis: "实际推导保留两个变量" + payload }, undefined, "paper_review");
  assert.match(
    full,
    /全文数学审稿[^]*主模型与适用范围[^]*与作者指定的模型和范围一致[^]*模型核查依据[^]*实际推导保留两个变量/
  );
  assert.doesNotMatch(full, /<script>|<img src=x/);
  assert.match(
    render({ result: "supporting_only", basis: "辅助引理无需周期性" }),
    /仅适用于辅助引理[^]*辅助引理无需周期性/
  );
  const basis = "仅对 f(u) 进行了推导。";
  const blocked = render({ result: "mismatch", basis }, "主模型不符。" + basis);
  assert.match(blocked, /本地核查未通过[^]*仅对 f\(u\) 进行了推导[^]*模型或适用范围不符/);
  assert.equal(blocked.split("<details")[0].split(basis).length, 2);
  const unclear = render({ result: "unclear", basis: " " }, "缺少依据");
  assert.match(unclear, /无法确认模型或适用范围[^]*模型核查依据[^]*未记录/);
  for (const card of [blocked, unclear, render({ result: "matches", basis: "已对照模型" }, "引用存在问题")])
    assert.doesNotMatch(card, />通过<\/span>/);
  const unknown = render({ result: payload, basis: "未知结果" }, "未知格式");
  assert.match(unknown, /主模型与适用范围[^]*未识别/);
  assert.doesNotMatch(unknown, /<script>|<img src=x/);
});

test("source cards show backend purposes and lookup history without promoting matches or mutating records", () => {
  const m = evidencePage({ id: "E2", source: "B", status: "unverified" });
  m.doctor = { sources: { S: { purpose: "model" } } };
  Object.assign(m.state.sources.S, { origin: "local", filename: "model.tex", required: true });
  m.state.sources.B = { id: "B", purpose: "reference", title: "Example" };
  m.state.inquiries = Object.freeze([
    {
      source: "S",
      purpose: "model",
      query: "first " + payload,
      reason: payload,
      status: "missing",
      intent: "context",
      chars: 0,
      ids: [],
    },
    {
      source: "B",
      purpose: "reference",
      query: "second",
      reason: "proof",
      status: "found",
      intent: "citation",
      chars: 1234,
      ids: ["E2"],
      windows: { "text:1": { start: 1, end: 1235, digest: "synthetic" } },
    },
  ]);
  m.state.review_queue = ["E2"];
  const snapshot = JSON.stringify(m);
  const html = sourcesPage(m);
  assert.match(html, /模型参考 · 不可引用 · 启动需原文授权/);
  assert.match(html, /仅按需查阅模型和定义/);
  assert.doesNotMatch(html, /书目待核对|<script>|<img src=x|已核实/);
  assert.match(html, /按需查找记录 · 2/);
  assert.match(html, /参考文献 · 核查引用 · 找到片段 · 1,234 字符/);
  assert.match(html, /模型参考 · 不可引用 · 理解背景 · 未找到 · 0 字符/);
  assert.match(html, /片段位置与校验值[^]*synthetic/);
  assert.ok(html.indexOf("second") < html.indexOf("first"));
  assert.match(html, /选定待核对.*E2/);
  assert.match(html, /核实状态[^]*未核实/);
  assert.equal(JSON.stringify(m), snapshot);
});

test("prior evidence verdicts stay visible when the source is now model-only", () => {
  const row = Object.freeze({
    id: "E8",
    source: "S",
    page: "one",
    quote: "part",
    status: "verified",
    relation: "direct",
    original_sha256: "d",
  });
  const m = evidencePage(row);
  m.state.sources.S.purpose = "model";
  for (const html of [sourcesPage(m), excerptView(m, "E8", { one: "part" })]) {
    assert.match(html, /核实状态[^]*已核实/);
    assert.match(html, /原记录的适用关系[^]*可直接引用[^]*当前用途[^]*模型参考 · 不可引用/);
  }
});

test("a planning lookup shows its destination on the desk, in confirmation and in the history", () => {
  const m = evidencePage();
  Object.assign(m, {
    path: "/fixture",
    errors: [],
    events: [],
    history: [{ stage: "lookup" }],
    calls: [],
    config: readConfig(priceForm([]), []),
  });
  Object.assign(m.status, { status: "paused", usage: {} });
  const request = {
    source: "S",
    purpose: "reference",
    intent: "context",
    status: "pending",
    query: "pdf:4",
    reason: "Read the end of the definition.",
    return_to: "plan",
  };
  Object.assign(m.state, { stage: "lookup", claims: {}, reviews: [], open: [], brief: b, inquiries: [request] });
  const model = { model: sol };
  const terms = {
    options: { action: "resume" },
    shared: ["S"],
    usage: {},
    models: { write: model, referee: model },
    config: m.config,
  };
  const view = () => desk(m, "overview", {});
  for (const panel of [view(), launchForm(m), confirmation(m, terms)])
    assert.match(panel, /定向查找 · S · pdf:4 · 查找后继续设计路线/);
  assert.match(view(), /aria-current="step"><span>02<\/span>设计路线/);
  assert.match(sourcesPage(m), /待查找 · 规划时查找/);
  delete request.return_to;
  assert.match(view(), /查找后继续数学探索/);
  assert.match(sourcesPage(m), /待查找 · 探索时查找/);
  Object.assign(request, { status: "found", chars: 222, return_to: "plan" });
  const history = sourcesPage(m);
  assert.match(history, /找到片段 · 222 字符 · 规划时查找/);
  assert.match(history, /背景查找仅提供有限的原文片段.*引用仍需独立核对/);
  assert.doesNotMatch(history, /已核实/);
  m.state.context_recalls = [{ index: 0, revision: 37 }];
  assert.match(sourcesPage(m), /R37 调回历史片段/);
});

test("legacy open plans with reference context offer a conditional check before resuming", () => {
  const m = evidencePage();
  Object.assign(m, {
    path: "/fixture",
    engine: "new",
    errors: [],
    events: [],
    history: [{ stage: "partial" }],
    calls: [],
    config: readConfig(priceForm([]), []),
  });
  Object.assign(m.status, { status: "conflict", usage: {} });
  const found = { source: "S", purpose: "reference", status: "found", intent: "context", query: "pdf:3" };
  Object.assign(m.state, {
    stage: "partial",
    claims: {},
    reviews: [],
    brief: b,
    open: [{ stage: "plan", cause: "open", reason: "Missing definition." }],
    inquiries: [found],
  });
  const view = () => desk(m, "overview", {});
  assert.match(view(), /升级会检查能否复用已找到的参考片段.*若检查通过.*暂停在路线设计阶段/);
  assert.match(view(), /测试并升级/);
  assert.doesNotMatch(view(), /data-action="run"/);
  for (const change of [
    { claims: { T: {} } },
    { repair: { minimum: 5 } },
    { open: [{ stage: "prove", cause: "open" }] },
    { open: [{ stage: "plan", cause: "change_goal" }] },
    { inquiries: [{ ...found, purpose: "model" }] },
    { inquiries: [{ ...found, status: "missing" }] },
    { inquiries: [{ ...found, intent: "citation" }] },
  ]) {
    const state = { ...m.state, ...change };
    assert.doesNotMatch(desk({ ...m, state }, "overview", {}), /复用已找到的参考片段/);
  }
  m.state.engine = m.engine;
  assert.doesNotMatch(view(), /复用已找到的参考片段/);
  m.state.stage = "plan";
  m.status.status = "paused";
  m.start = "resume";
  assert.match(view(), /data-action="run"[^]*恢复研究/);
  assert.doesNotMatch(view(), /测试并升级/);
  Object.assign(m.state, {
    open: [],
    routes: [],
    failures: [{ stage: "plan", legacy_plan_call: 41, legacy_revision: 66, reason: "Missing definition." }],
  });
  assert.match(desk(m, "claims", {}), /旧规划记录 · R66[^]*以下为历史判断[^]*旧规划 #41/);
});

test("legacy topic prompts a scope check and an autonomous witness leaves the genuine case visible", () => {
  const m = evidencePage();
  Object.assign(m, {
    path: "/fixture",
    errors: [],
    events: [],
    history: [{ stage: "refuted" }],
    calls: [],
    config: readConfig(priceForm([]), []),
  });
  Object.assign(m.status, { status: "refuted", usage: {} });
  Object.assign(m.state, {
    stage: "refuted",
    target: "T",
    claims: { T: { statement: "Old model f(u) " + payload } },
    reviews: [],
    open: [{ cause: "outside_counterexample", id: "genuine", reason: "Autonomous witness." }],
    brief: { ...b, topic: "pilot", cases: { genuine: "真正时空周期 " + payload } },
  });
  const view = () => desk(m, "overview", { template: { topic: "pilot", model_tex: "f(t,x,u)" } });
  assert.match(view(), /当前主命题[^]*Old model f\(u\)[^]*核对时空周期模型/);
  assert.match(launchForm(m), /当前主命题[^]*Old model f\(u\)/);
  m.state.brief.model_tex = "f(t,x,u)";
  assert.doesNotMatch(view(), /核对时空周期模型|<script>|<img src=x/);
  assert.match(view(), /genuine · 反例未涉及，仍待判定[^]*真正时空周期[^]*Autonomous witness/);
});

test("subscription review timeouts distinguish elapsed time from settings before and after upgrade", () => {
  const m = evidencePage();
  const receipt = {
    provider: "codex",
    role: "paper_review",
    status: "failed",
    id: 132,
    elapsed_seconds: 900,
    timed_out: true,
    reserved_tokens: 184845,
    revision: 152,
    subject: "article",
  };
  Object.assign(m, {
    path: "/fixture",
    errors: [],
    events: [],
    history: [{ stage: "paper_review" }],
    calls: [receipt],
    config: { ...readConfig(priceForm([]), []), provider: "codex", timeout_seconds: 1800 },
  });
  m.doctor = {
    checks: { credentials: "ok", write: "writer", referee: "reader" },
    tools: {},
    programs: {},
    available_engines: [],
  };
  Object.assign(m.status, { status: "paused", usage: {}, reason: "Codex CLI 超时，已停止本次调用。" });
  Object.assign(m.state, { stage: "paper_review", claims: {}, reviews: [], open: [], brief: b });
  const view = () => desk(m, "overview", {});
  assert.match(view(), /#132 超时，历时 900 秒。当前单次上限 1,800 秒[^]*核对请求超时/);
  m.state.paper = { part: "body" };
  assert.match(view(), /上次 数学正文独立审稿 #132 超时/);
  assert.match(settingsPage(m, []), /#132 超时[^]*请求超时（秒）/);
  assert.match(costBreakdown(receipt), /调用耗时[^]*900 秒[^]*预留 184,845 tokens/);
  assert.doesNotMatch(costBreakdown(receipt), /当时的请求超时上限/);
  const model = { model: "reader", rates: null };
  const terms = {
    config: m.config,
    usage: { total_tokens: 0, calls: 1 },
    options: { action: "resume" },
    shared: [],
    models: { write: model, referee: model },
  };
  assert.match(confirmation(m, terms), /#132 超时[^]*恢复会发起新调用/);
  receipt.timeout_seconds = 895;
  m.status.reason = "仅更新了论文排版模板。";
  assert.match(view(), /历时 900 秒，当时上限 895 秒[^]*仅更新了论文排版模板/);
  assert.match(costBreakdown(receipt), /当时的请求超时上限[^]*895 秒/);
  assert.match(upgradeNotice({ stage: "paper_review", paper: { part: "body" } }), /另存候选稿[^]*独立审查/);
  m.config.provider = "openai";
  assert.doesNotMatch(view(), /核对请求超时/);
  m.config.provider = "codex";
  m.calls.push({ ...receipt, id: 133, status: "ok", timed_out: false });
  assert.doesNotMatch(view(), /核对请求超时/);
});

test("an earlier max_usd pause stays inspectable after selecting Codex, without suggesting an API budget increase", () => {
  const m = evidencePage();
  Object.assign(m, {
    path: "/fixture",
    errors: [],
    events: [],
    history: [{ stage: "write" }],
    calls: [],
    config: readConfig(priceForm([]), []),
  });
  m.doctor = {
    checks: { writing_rules: "ok", credentials: "ok", write: "writer", referee: "reader" },
    tools: {},
    programs: {},
    available_engines: [],
  };
  Object.assign(m.status, {
    status: "paused",
    usage: {},
    reason: "累计 max_usd 预算不足，本次预留后需 50.931852，上限 50。",
  });
  Object.assign(m.state, { stage: "write", claims: {}, reviews: [], open: [], brief: b });
  const view = () => desk(m, "overview", {});
  assert.match(view(), /调整预算或切换至 Codex 订阅/);
  m.config.provider = "codex";
  assert.match(view(), /下次恢复将使用 Codex 订阅[^]*上次 API 暂停原因[^]*50.931852/);
  assert.doesNotMatch(view(), /调整预算或切换至 Codex 订阅/);
});

test("a complete run counts producing stages, never API calls, partial histories or manual checkpoints", () => {
  const m = evidencePage();
  Object.assign(m, {
    path: "/fixture",
    errors: [],
    events: [
      { status: "paused", revision: 11 },
      { status: "running", revision: 8 },
      { status: "running", revision: 6 },
    ],
    history: [
      { revision: 7, stage: "explore" },
      { revision: 8, stage: "lookup", event: "explore → lookup" },
      { revision: 9, stage: "lookup", event: "lookup → lookup" },
      { revision: 10, stage: "explore", event: "lookup → explore" },
      { revision: 11, stage: "plan", event: "explore → plan" },
    ],
    calls: [],
    config: readConfig(priceForm([]), []),
  });
  Object.assign(m.status, { status: "paused", usage: {} });
  Object.assign(m.state, { stage: "plan", claims: {}, reviews: [], open: [], brief: b });
  const view = () => desk(m, "overview", {});
  assert.match(view(), /本轮步骤分布[^]*R8 → R11 · 定向查找 2 步 · 数学探索 1 步/);
  m.history.at(-1).event = "restore";
  assert.doesNotMatch(view(), /本轮步骤分布/);
  m.history.at(-1).event = "explore → plan";
  m.events.length = 1;
  assert.doesNotMatch(view(), /本轮步骤分布/);
});

test("overview and launch show the author goal, current lookup or selected reviews and explicit compatibility mode", () => {
  const m = evidencePage({ id: "E2", status: "verified" });
  Object.assign(m, {
    path: "/fixture",
    errors: [],
    events: [],
    history: [{ stage: "explore" }, { stage: "lookup" }],
    calls: [{ id: 9, role: "explore", subject: payload, usage: { total_tokens: 1541 } }],
    config: readConfig(priceForm([]), []),
  });
  Object.assign(m.status, { status: "paused", evidence: 157, usage: {} });
  Object.assign(m.state, {
    stage: "lookup",
    claims: {},
    reviews: [],
    open: [],
    brief: { ...b, goal: "Original goal " + payload, model_tex: "f(t,x,u)" + payload },
    exploration: { question: "Candidate question", obstacle: "Open difficulty " + payload },
    inquiries: [{ source: "S", query: "specific term " + payload, status: "pending" }],
  });
  m.state.sources.S.purpose = "model";
  const view = () => desk(m, "overview", {});
  const model = { model: sol };
  const terms = {
    options: { action: "resume" },
    shared: ["S"],
    usage: {},
    models: { write: model, referee: model },
    config: m.config,
  };
  const html = view();
  for (const panel of [html, launchForm(m), confirmation(m, terms)]) {
    assert.match(panel, /Original goal/);
    assert.match(panel, /锁定的主模型片段[^]*f\(t,x,u\)/);
    assert.match(panel, /定向查找 · S · specific term/);
    assert.match(panel, /按需查找.*不预先通读全文/);
    assert.doesNotMatch(panel, /<img src=x|<script>/);
  }
  assert.match(html, /Candidate question[^]*Open difficulty/);
  assert.match(html, /aria-current="step"><span>01<\/span>数学探索/);
  assert.match(html, /最近调用[^]*#9 · 数学探索[^]*1,541 tokens/);
  assert.doesNotMatch(html, /\/ 157|文献核查/);
  assert.match(confirmation(m, terms), /模型参考 · 不可引用/);
  assert.doesNotMatch(launchForm(m, true), /Original goal|specific term/);
  m.state.stage = "collect";
  assert.match(view(), /检查资料授权/);
  assert.doesNotMatch(view(), /收集文献/);
  m.state.stage = "source_review";
  assert.match(view(), /恢复后转入数学探索/);
  m.state.review_queue = ["E2", "E5"];
  assert.match(view(), /独立核对选定证据 · E2、E5/);
  m.config.literature_mode = "exhaustive";
  assert.match(view(), /现有查找和选定证据继续按需处理/);
  assert.match(view(), /独立核对选定证据 · E2、E5/);
  delete m.state.inquiries;
  delete m.state.review_queue;
  assert.match(view(), /aria-current="step"><span>01<\/span>文献核查/);
  assert.doesNotMatch(view(), /独立核对选定证据/);
  assert.match(confirmation(m, terms), /兼容模式.*大量步骤和 API 额度/);
  m.engine = "next";
  assert.match(view(), /停止旧的前置文献核查队列.*保留旧引擎/);
});

test("undated local manuscript proposals and checked identities remain separate from evidence verdicts", () => {
  const m = evidencePage({ id: "E2", source: "S", status: "unverified", relation: "method", quote: "See the proof." });
  const doc = m.state.sources.S;
  Object.assign(doc, {
    origin: "local",
    filename: "sample.tex",
    title: "",
    year: "",
    authors: "",
    version: "",
    allow_api: true,
  });
  const fields = {
    kind: "local_manuscript",
    title: "Example " + payload,
    authors: "A. Example",
    version: "Local copy SHA-256 abc",
  };
  const bibliography = { fields, reading_call: 1, version_source: "local_digest" };
  m.state.literature = [{ part: "S.1", pages: ["text:1"], summary: "", bibliography }];
  const pending = sourcesPage(m);
  assert.match(pending, /本地手稿候选 · 年份未注明 · 书目待独立核对/);
  assert.match(pending, /提取书目 #1/);
  assert.doesNotMatch(pending, /书目已独立核对|<script>|<img src=x/);
  m.state.literature.push({
    part: "S.lookup2",
    source: "S",
    pages: ["text:2"],
    summary: "",
    bibliography: { ...bibliography, reading_call: 3 },
  });
  assert.match(sourcesPage(m), /提取书目 #3/);
  m.state.literature.pop();
  Object.assign(doc, fields);
  assert.doesNotMatch(sourcesPage(m), /书目已独立核对/);
  doc.metadata_receipt = { reading_call: 1, review_call: 15, version_source: "local_digest" };
  const before = JSON.stringify(m);
  const checked = sourcesPage(m);
  assert.match(checked, /本地手稿 · 年份未注明 · 书目已独立核对/);
  assert.match(checked, /独立核对 #15/);
  assert.match(checked, /版本按本机副本标识/);
  assert.match(checked, /核实状态[^]*未核实/);
  assert.doesNotMatch(checked, /书目待|手稿候选|已核实|<script>|<img src=x/);
  assert.equal(JSON.stringify(m), before);
});

test("missing years alone never classify a source as a manuscript", () => {
  const m = evidencePage();
  const doc = m.state.sources.S;
  Object.assign(doc, { origin: "local", filename: "sample.tex", year: "", authors: "A. Example" });
  assert.match(sourcesPage(m), /书目待核对/);
  assert.doesNotMatch(sourcesPage(m), /本地手稿/);
  m.state.literature = [{ part: "S.1", pages: [], summary: "", bibliography: { error: "缺少年份" } }];
  assert.match(sourcesPage(m), /缺少年份/);
  assert.doesNotMatch(sourcesPage(m), /本地手稿/);
});

const cardIds = html => [...html.matchAll(/<article class="evidence" id="evidence-([^"]+)"/g)].map(m => m[1]);

test("R11 displays E1, E2, …, E10 in numeric order without changing checkpoint keys or actions", () => {
  const expected = Array.from({ length: 14 }, (_, i) => "E" + (i + 1));
  const m = evidencePage(...[...expected].sort().map(id => Object.freeze({ id, source: "S", quote: "quote " + id })));
  Object.freeze(m.state.evidence);
  const before = JSON.stringify(m.state);
  const page = sourcesPage(m);
  assert.deepEqual(cardIds(page), expected);
  for (const id of expected) {
    const card = page.split(`id="evidence-${id}"`)[1].split("</article>")[0];
    assert.ok(card.includes(`<blockquote>quote ${id}</blockquote>`));
    assert.ok(card.includes(`data-action="evidence" data-id="${id}"`));
  }
  assert.equal(JSON.stringify(m.state), before);
});

test("legacy evidence keeps original IDs, numeric ties and nonstandard records in stable order", () => {
  const m = evidencePage({ id: "Z-old" }, { id: "E10" }, { id: "E02" }, { id: "E2a" }, { id: "E2" }, { id: "A-old" });
  m.state.evidence.E1 = Object.freeze({ source: "S", quote: "key only" });
  const before = JSON.stringify(m.state);
  const page = sourcesPage(m);
  assert.deepEqual(cardIds(page), ["E1", "E02", "E2", "E10", "Z-old", "E2a", "A-old"]);
  const first = page.split('id="evidence-E1"')[1].split("</article>")[0];
  assert.match(first, /data-action="evidence" data-id="E1"/);
  assert.doesNotMatch(first, /&quot;id&quot;|undefined/);
  assert.equal(JSON.stringify(m.state), before);
  assert.match(sourcesPage(evidencePage()), /暂无可核查的引文/);
});

test("R11 E13 and E14 separate identical raw values and locating the quote leaves both unchanged", () => {
  const make = id =>
    Object.freeze({
      id,
      source: "S",
      page: "pdf:2",
      locator: "Lemma 1",
      quote: "α<β",
      original_sha256: "d",
      status: "unverified",
      relation: "unverified",
    });
  const m = evidencePage(make("E13"), make("E14"));
  const before = JSON.stringify(m);
  const page = sourcesPage(m);
  const fields =
    /<dt>核实状态<\/dt><dd>[^]*?>未核实<\/span><\/dd>[^]*?<dt>适用关系<\/dt><dd>[^]*?>尚未判定<\/span><\/dd>/;
  for (const id of ["E13", "E14"]) {
    const card = page.split(`id="evidence-${id}"`)[1].split("</article>")[0];
    assert.match(card, fields);
    assert.equal(card.match(/>未核实<\/span>/g).length, 1);
    assert.match(card, /&quot;status&quot;: &quot;unverified&quot;/);
    assert.match(card, /&quot;relation&quot;: &quot;unverified&quot;/);
  }
  const located = excerptView(m, "E13", { "pdf:2": "Lemma 1. α<β." });
  assert.match(located, fields);
  assert.match(located, /<mark>α&lt;β<\/mark>/);
  assert.match(located, /高亮.*不改变核实状态/);
  assert.doesNotMatch(located, /已核实|可直接引用/);
  assert.equal(JSON.stringify(m), before);
});

test("the reading's proposed use stays distinct from verification and the independent determination", () => {
  for (const [relation, title] of [
    ["direct", "可直接引用"],
    ["bridge", "需桥接论证"],
    ["method", "仅借用方法"],
  ]) {
    const html = sourcesPage(evidencePage({ id: "E1", status: "verified", relation }));
    assert.match(html, /核实状态.*>已核实</);
    assert.match(html, new RegExp("适用关系.*>" + title + "<"));
  }
  const mismatch = sourcesPage(
    evidencePage({
      id: "E2",
      status: "disputed",
      relation: "direct",
      review: { relation: "method", identity: "match" },
    })
  );
  assert.match(mismatch, /核实状态.*核对有疑点/);
  assert.match(mismatch, /适用关系.*初判.*可直接引用/);
  assert.match(mismatch, /独立核对的适用关系.*仅借用方法/);
  assert.doesNotMatch(mismatch, />已核实</);
  const failed = sourcesPage(evidencePage({ id: "E3", status: "rejected", relation: "bridge" }));
  assert.match(failed, /核实状态.*定位失败/);
  assert.match(failed, /适用关系.*初判.*需桥接论证/);
  assert.match(failed, /以下候选引文不能用于证明/);
  const related = sourcesPage(evidencePage({ id: "E4", status: "unverified", relation: "related" }));
  assert.match(related, /核实状态.*未核实/);
  assert.match(related, /适用关系.*仅作对照，不作推导依据/);
});

test("legacy evidence fields remain independent when absent, old, or unfamiliar", () => {
  const render = row =>
    sourcesPage(evidencePage({ id: "Old", ...row }))
      .split('id="evidence-Old"')[1]
      .split("</article>")[0];
  const absent = render({ review: { relation: "direct", identity: "match" } });
  assert.match(absent, /核实状态.*未记录/);
  assert.match(absent, /适用关系.*未记录/);
  assert.match(absent, /独立核对的适用关系.*可直接引用/);
  assert.doesNotMatch(absent, /已核实|undefined|null/);
  assert.match(render({ status: "verified", relation: null }), /适用关系.*未记录/);
  assert.match(render({ status: null, relation: "unknown" }), /适用关系.*尚未判定/);
  assert.match(render({ status: "unknown", relation: "" }), /核实状态.*未知/);
  assert.match(render({ relation: "unrelated" }), /适用关系.*不适用/);
  const unfamiliar = render({ status: "accepted", relation: payload, review: { relation: "constructor" } });
  assert.match(unfamiliar, /核实状态.*未识别.*accepted/);
  assert.match(unfamiliar, /适用关系.*未识别.*&lt;script&gt;/);
  assert.match(unfamiliar, /独立核对的适用关系.*未识别.*constructor/);
  assert.doesNotMatch(unfamiliar, /<script>|<img src=x|已核实|已验收|badge good/);
});

test("quote highlighting requires a recorded original checksum and a single occurrence on that page", () => {
  const m = {
    id: "test",
    status: { revision: 4 },
    state: {
      sources: { S: { original: "x", files: { x: "d" }, title: "Source" } },
      evidence: { E: { source: "S", page: "pdf:2", quote: "α<β", original_sha256: "d" } },
    },
  };
  const view = page => excerptView(m, "E", { "pdf:2": page });
  assert.match(view("A α<β B"), /<mark>α&lt;β<\/mark>/);
  assert.doesNotMatch(view("A α<β B α<β"), /<mark>/);
  m.state.sources.S.files.x = "other";
  assert.doesNotMatch(view("A α<β B"), /<mark>/);
  delete m.state.evidence.E.original_sha256;
  delete m.state.sources.S.files.x;
  assert.doesNotMatch(view("A α<β B"), /<mark>/);
});

test("R11 E3 requests a read-only diagnostic by checkpoint key, not display ID, and preserves the rejection", () => {
  const key = "legacy E3/原文?";
  const m = evidencePage({ id: "E2", source: "S", status: "unverified" });
  m.state.evidence[key] = Object.freeze({
    id: "E3",
    source: "S",
    status: "rejected",
    relation: "unverified",
    page: "pdf:2",
    locator: "Lemma 1",
    quote: "α<β",
  });
  const before = JSON.stringify(m);
  assert.equal(evidencePagesPath(m, key), "pages/11/S/" + encodeURIComponent(key));
  assert.equal(evidencePagesPath(m, "E2"), "pages/11/S");
  const cards = sourcesPage(m);
  assert.match(cards, /当次定位检查未通过。以下候选引文不能用于证明/);
  assert.doesNotMatch(cards, /无法在原文唯一定位/);
  const diagnostic = Object.freeze({ matched: true, original_sha256: "d", message: "复查已匹配 <原文>。" });
  const located = excerptView(m, key, { "pdf:2": "Lemma 1. α<β." }, diagnostic);
  assert.match(located, /历史记录[^]*核实状态[^]*定位失败[^]*本次只读复查/);
  assert.match(located, /复查已匹配 &lt;原文&gt;/);
  assert.match(located, /<mark>α&lt;β<\/mark>/);
  assert.match(located, /不改变历史核实状态.*不能用于证明/);
  assert.doesNotMatch(located, /已核实|<原文>/);
  assert.equal(JSON.stringify(m), before);
});

test("a rejected excerpt cannot bypass a failed diagnostic, conflicting hashes or ambiguous page match", () => {
  const item = { id: "E3", status: "rejected", source: "S", page: "pdf:2", quote: "α<β" };
  const matched = { matched: true, original_sha256: "d", message: "只读结果" };
  const render = (diagnostic, fields = {}, page = "A α<β B", digest = "d") => {
    const m = evidencePage({ ...item, ...fields });
    m.state.sources.S.files.x = digest;
    return excerptView(m, "E3", { "pdf:2": page }, diagnostic);
  };
  for (const diagnostic of [
    undefined,
    null,
    { ...matched, matched: "true" },
    { ...matched, matched: false },
    { ...matched, original_sha256: "other" },
    { matched: true },
  ]) {
    assert.doesNotMatch(render(diagnostic), /<mark>/);
    assert.doesNotMatch(render(diagnostic, { original_sha256: "d" }), /<mark>/);
  }
  assert.match(render({ ...matched, matched: false, message: "哈希不一致 <script>" }), /哈希不一致 &lt;script&gt;/);
  assert.match(render(matched, { original_sha256: "d" }), /<mark>α&lt;β<\/mark>/);
  assert.doesNotMatch(render(matched, { original_sha256: "old" }), /<mark>/);
  assert.doesNotMatch(render(matched, { original_sha256: null }), /<mark>/);
  assert.doesNotMatch(render(matched, { status: "unverified" }), /<mark>/);
  assert.doesNotMatch(render({ ...matched, original_sha256: "" }, {}, "α<β", ""), /<mark>/);
  for (const page of ["α<β α<β", "no match", null]) assert.doesNotMatch(render(matched, {}, page), /<mark>/);
});

test("upgrade notices distinguish unsectioned drafts, new manuscripts and completed deliveries", () => {
  for (const stage of ["write", "paper_review", "polish", "compile"]) {
    const s = { stage, claims: { T: { status: "reviewed" } }, paper: { kind: "draft", math: {} } };
    assert.match(upgradeNotice(s), /费用记录[^]*已复核的命题[^]*版本历史[^]*重新组织数学正文[^]*摘要与引言/);
    assert.doesNotMatch(upgradeNotice({ ...s, paper: { part: "article" } }), /重新组织/);
    assert.doesNotMatch(upgradeNotice({ ...s, delivery: {} }), /重新组织/);
  }
  assert.match(upgradeNotice({ stage: "awaiting_acceptance", delivery: {} }), /不会自动重写/);
});

test("paper milestones distinguish body, full draft and legacy TeX with stage-specific review links", () => {
  const m = evidencePage();
  m.state.stage = "write";
  assert.match(paperPage(m), /先完成数学正文[^]*独立审稿[^]*摘要与引言/);
  m.state.paper = { kind: "draft", digest: "abc", author_call: 17, part: "body", sections: ["The model", payload] };
  m.state.stage = "paper_review";
  assert.equal(currentStage(m.state, {}), "数学正文独立审稿");
  const html = paperPage(m);
  assert.match(html, /数学正文候选稿[^]*正文数学审查[^]*章节目录[^]*The model[^]*&lt;script&gt;/);
  assert.match(html, /正文写作 #17[^]*data-action="tex"[^]*\/artifact\/11\/paper\/main.tex/);
  assert.doesNotMatch(html, /<img src=x|<script>|全文数学审查|data-action="accept"|paper\.zip|润色复核/);
  m.state.paper.math = { call: 18 };
  m.state.stage = "write";
  assert.equal(currentStage(m.state, {}), "撰写摘要与引言");
  assert.match(paperPage(m), /正文审稿 #18/);
  m.state.paper = { ...m.state.paper, part: "article", math: null, front_call: 19 };
  const article = paperPage(m);
  assert.match(article, /完整论文候选稿[^]*全文数学审查[^]*尚未通过复核/);
  assert.match(article, /正文写作 #17[^]*摘要与引言 #19/);
  m.state.paper = { kind: "draft", digest: "abc", author_call: 9 };
  assert.match(paperPage(m), /<h2>候选稿<\/h2>[^]*写作 #9/);
  assert.doesNotMatch(paperPage(m), /数学正文候选稿|章节目录|摘要与引言/);
});

test("independent writing reasons are visible and safely escaped alongside mathematical findings", () => {
  const m = evidencePage();
  m.calls = [];
  const presentation = {
    headings: "On topic",
    notation: "Symbols",
    statements: "Conditions",
    proofs: "Short",
    issues: [{ location: payload, repair: "Define a first" }],
  };
  const audit = {
    decision: "clear",
    checks: { scope: "ok" },
    findings: [],
    inspected: [],
    sources: [],
    cases: [],
    presentation,
  };
  m.state.reviews = [{ role: "paper_review", part: "body", revision: 12, call: 5, audit }];
  const view = reviewsPage(m);
  assert.match(view, /写作待修订/);
  assert.match(view, /数学正文独立审稿[^]*论文写作核查 · 1 处待修订/);
  assert.match(view, /On topic[^]*Symbols[^]*Conditions[^]*Short[^]*&lt;script&gt;[^]*Define a first/);
  assert.doesNotMatch(view, /<img src=x|<script>/);
  delete audit.presentation;
  assert.doesNotMatch(reviewsPage(m), /论文写作核查/);
});

test("server gates and positive confirmation are reflected in actual controls", () => {
  const m = {
    activity: { active: false },
    status: { revision: 1, status: "ready", usage: {} },
    state: { stage: "collect", sources: {}, brief: b, engine: "engine" },
    engine: "engine",
    config: { tools: {} },
    errors: [],
    doctor: { model_blockers: ["budget"] },
    stamp: "current",
    start: "run",
    id: "abcd",
    path: "/tmp/selected",
  };
  assert.deepEqual(barriers(m), ["budget"]);
  assert.doesNotMatch(toolbar(m), /data-action="run"/);
  m.doctor.model_blockers = [];
  assert.match(toolbar(m), /data-action="run"/);
  m.activity.active = true;
  m.status.status = "running";
  assert.match(toolbar(m), /data-action="pause"/);
  assert.doesNotMatch(toolbar(m), /data-action="run"/);
  const model = { model: "writer" };
  m.state.sources.Local1 = { filename: "示例.pdf", original: "stored.pdf", version: "" };
  const html = confirmation(m, {
    options: { action: "run" },
    shared: ["explicit", "Local1"],
    usage: {},
    models: { write: model, referee: model },
    config: {
      public_queries: [],
      tools: { compile: true },
      budget: { max_calls: 1 },
      prices_per_million: { writer: { input: 1, output: 2 } },
    },
  });
  assert.match(html, /name="confirm"\s+required/);
  assert.match(html, /explicit/);
  assert.match(html, /Local1 · 示例.pdf \(含原文\)/);
  assert.match(html, /OpenAI API/);
  assert.doesNotMatch(html, /name="confirm" checked/);
  assert.doesNotMatch(paperPage(m), /data-action="accept"|paper\.zip/);
});
