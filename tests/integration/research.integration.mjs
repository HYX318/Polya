// Drive the actual browser controller over the actual HTTP handler. There is
// no browser or network dependency in this CI suite. The separate Playwright
// test exercises the native DOM, validation and responsive viewports.
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import assert from "node:assert/strict";
import test from "node:test";

class Surface extends EventTarget {
  innerHTML = "";
  textContent = "";
  hidden = false;
  open = false;
  value = "";
  dataset = {};
  classList = { toggle() {} };
  children = new Map();
  querySelector(key) {
    if (key === ".inline-error") return null;
    if (!this.children.has(key)) this.children.set(key, new Surface());
    return this.children.get(key);
  }
  querySelectorAll() {
    return [];
  }
  get parentElement() {
    return this;
  }
  setAttribute(k, v) {
    this[k] = v;
  }
  removeAttribute(k) {
    delete this[k];
  }
  prepend(node) {
    throw Error("Unexpected form error " + node.textContent);
  }
  contains() {
    return false;
  }
  close() {
    this.open = false;
  }
  showModal() {
    this.open = true;
  }
  focus() {}
  scrollIntoView() {}
}
const NativeForm = globalThis.FormData;

test("research controller, real HTTP, checkpointed offline proof and independent review", async t => {
  const backend = spawn(process.env.PYTHON || "python3", ["-B", "-m", "tests.integration.research_backend"], {
    cwd: new URL("../../", import.meta.url),
    stdio: ["pipe", "pipe", "inherit"],
  });
  const done = new Promise(resolve => backend.once("exit", resolve));
  t.after(async () => {
    backend.stdin.end();
    assert.equal(await done, 0);
  });
  const pending = [],
    requests = [];
  const initial = new Promise(resolve => pending.push(resolve));
  createInterface({ input: backend.stdout }).on("line", line => pending.shift()(JSON.parse(line)));
  const { parent, config } = await initial;
  const template = readFileSync(new URL("../../web/static/research.html", import.meta.url), "utf8");
  const ids = new Map([...template.matchAll(/\sid="([^"]+)"/g)].map(([, id]) => [id, new Surface()]));
  ids.set("pending-refs", new Surface());
  ids.set("copy-summary", new Surface());
  const view = ids.get("desk-view"),
    panel = ids.get("panel"),
    notice = ids.get("notice");
  const handlers = new Map(),
    win = new EventTarget(),
    loc = { hash: "#new" },
    body = new Surface();
  const nativeTimeout = globalThis.setTimeout;
  let roles = [],
    poll,
    holdModels,
    modelsOffline = false;
  const pushState = (_state, _name, hash) => {
    loc.hash = hash;
  };
  Object.assign(globalThis, {
    window: Object.assign(win, {
      scrollTo() {},
      scrollY: 0,
      confirm() {
        return true;
      },
    }),
    innerWidth: 1250,
    location: loc,
    history: { pushState, replaceState: pushState },
    document: {
      body,
      compatMode: "CSS1Compat",
      getElementById: k => ids.get(k),
      addEventListener: (k, f) => handlers.set(k, f),
      createElement: () => new Surface(),
    },
    FormData: class extends NativeForm {
      constructor(form) {
        super();
        for (const [k, v] of form.entries) this.append(k, v);
      }
    },
    FileReader: class {
      async readAsDataURL(file) {
        this.result = "data:;base64," + Buffer.from(await file.arrayBuffer()).toString("base64");
        this.onload();
      }
    },
    setInterval: f => {
      poll = f;
    },
    setTimeout: (f, n) => nativeTimeout(f, n).unref(),
    fetch: async (url, { method, headers, body = "" }) => {
      requests.push([method, url, body]);
      if (url === "/api/research/models" && modelsOffline)
        return { ok: false, status: 503, json: async () => ({ error: "Offline <fixture>" }) };
      const result = new Promise(resolve => pending.push(resolve));
      backend.stdin.write(JSON.stringify([url, method, headers["X-Polya-Token"] || "", body]) + "\n");
      const [status, payload, calls] = await result;
      if (url === "/api/research/models" && holdModels) await holdModels;
      roles = calls;
      return { ok: status === 200, status, json: async () => payload, text: async () => payload };
    },
  });
  const wait = async condition => {
    for (let i = 0; i < 500 && !condition(); i++) await delay(10);
    assert.ok(condition(), (notice.innerHTML || view.innerHTML).slice(0, 1000));
  };
  const submit = async (type, entries = [], data = {}) => {
    assert.match((panel.open ? panel : view).innerHTML, new RegExp('data-form="' + type + '"'));
    const target = { dataset: { form: type }, entries, elements: { namedItem: key => data[key] } };
    handlers.get("submit")({ target, preventDefault() {} });
    await wait(() => !body["aria-busy"]);
    assert.ok(!notice.className?.includes("failure"), notice.innerHTML);
  };
  const click = async (action, id = "") => {
    const source = panel.open
      ? panel.innerHTML
      : view.innerHTML +
        ids.get("desk-tools").innerHTML +
        ids.get("pending-refs").innerHTML +
        (ids.get("price-guide")?.innerHTML || "");
    assert.ok(source.includes('data-action="' + action + '"'), "Missing " + action);
    const target = { dataset: { action, id }, closest: () => target };
    handlers.get("click")({ target, preventDefault() {} });
    await wait(() => !body["aria-busy"]);
  };
  await import("../../web/static/research.js");
  await wait(() => view.innerHTML.includes('data-form="create"'));
  assert.ok(!view.innerHTML.includes(".research/nonlocal"));
  assert.deepEqual(roles, []);
  const pick = async files => {
    const target = { name: "refs", files, value: "input" };
    handlers.get("change")({ target });
    await wait(() => !body["aria-busy"]);
    assert.equal(target.value, "");
  };
  const staged = ids.get("pending-refs");
  await pick([new File(["local A"], "笔记.txt"), new File(["discard"], "discard.md")]);
  await pick([new File(["local B"], "笔记.txt"), new File([Uint8Array.of(0, 255)], "scan.bin")]);
  assert.match(staged.innerHTML, /4 个文件/);
  await click("drop-ref", "1");
  assert.doesNotMatch(staged.innerHTML, /discard/);
  assert.match(staged.innerHTML, /3 个文件/);
  assert.match(ids.get("copy-summary").textContent, /复制 3 个文件/);
  assert.ok(!requests.some(([method]) => method === "POST"));
  await submit("create", [
    ["mode", "child"],
    ["path", parent],
    ["child", ".."],
    ["topic", "Parity"],
    ["goal", "Check."],
  ]);
  assert.match(staged.innerHTML, /3 个文件/);
  await submit("create", [
    ["mode", "child"],
    ["path", parent],
    ["child", "课题 1"],
    ["topic", "Parity"],
    ["goal", "Check whether doubling preserves parity."],
    ["assumptions.id", "A"],
    ["assumptions", "Even input."],
    ["cases.id", "Z"],
    ["cases", "Include zero."],
  ]);
  const go = async tab => {
    const id = loc.hash.split("/")[0];
    loc.hash = id + "/" + tab;
    win.dispatchEvent(new Event("hashchange"));
    await wait(() => view.innerHTML.includes('href="' + id + "/" + tab + '" aria-current="page"'));
  };
  assert.match(loc.hash, /\/sources\/setup$/);
  const refPath = join(parent, "课题 1", "ref");
  assert.equal(readdirSync(refPath).length, 3);
  assert.equal(readFileSync(join(refPath, "笔记.txt"), "utf8"), "local A");
  assert.equal(readFileSync(join(refPath, "笔记 (2).txt"), "utf8"), "local B");
  assert.deepEqual(readFileSync(join(refPath, "scan.bin")), Buffer.from([0, 255]));
  assert.match(view.innerHTML, /笔记 \(2\).txt/);
  assert.equal(view.innerHTML.match(/书目待核对/g).length, 2);
  assert.doesNotMatch(view.innerHTML, /data-action="source-ref"|API 可读/);
  assert.equal(requests.filter(([method, u]) => method === "POST" && u.endsWith("/sources")).length, 0);
  await click("pages", "Local1");
  assert.match(panel.innerHTML, /笔记.txt/);
  assert.match(panel.innerHTML, /local A/);
  await click("dismiss");
  // Removing a source retains its ref/ copy. Re-import works for old workspaces too.
  await click("remove-source", "Local1");
  assert.match(view.innerHTML, /data-action="source-ref" data-id="0"/);
  await click("source-ref", "0");
  assert.ok(!panel.open);
  assert.doesNotMatch(view.innerHTML, /data-action="source-ref"|API 可读/);
  assert.equal(view.innerHTML.match(/书目待核对/g).length, 2);
  assert.deepEqual(roles, []);
  await click("source");
  assert.doesNotMatch(panel.innerHTML, /name="allow_api" checked|name="id" required/);
  await submit("source", [], { "source-file": { files: [new File(["local C"], "直接上传.md")] } });
  assert.match(view.innerHTML, /直接上传.md/);
  assert.doesNotMatch(view.innerHTML, /API 可读/);
  await click("source", "Local3");
  await submit(
    "source",
    [
      ["id", "Local3"],
      ["purpose", "model"],
      ["allow_api", "on"],
    ],
    { "source-file": { files: [] } }
  );
  assert.match(view.innerHTML, /API 可读/);
  assert.match(view.innerHTML, /模型参考 · 不可引用/);
  await click("source", "Local3");
  const allow = { checked: true },
    replacement = {
      name: "source-file",
      files: [new File(["local D"], "替换稿.md")],
      form: { elements: { namedItem: key => (key === "allow_api" ? allow : null) } },
    };
  handlers.get("change")({ target: replacement });
  assert.equal(allow.checked, false);
  await submit("source", [["id", "Local3"]], { "source-file": replacement });
  assert.match(view.innerHTML, /替换稿.md/);
  assert.doesNotMatch(view.innerHTML, /API 可读/);
  await click("source-link");
  await submit("source", [
    ["id", "Ref"],
    ["title", "Missing reference"],
    ["year", "2020"],
    ["authors", "A. Example"],
    ["version", "v1"],
    ["doi", "10.1234/test"],
  ]);
  assert.match(view.innerHTML, /Missing reference/);
  const modelRequests = () => requests.filter(([, u]) => u === "/api/research/models");
  assert.deepEqual(modelRequests(), []);
  const pickers = new Surface(),
    form = view.querySelector("form");
  ids.set("model-pickers", pickers);
  const guide = new Surface();
  ids.set("price-guide", guide);
  form.dataset.form = "config";
  form.entries = [
    ["model", "test-writer"],
    ["review_model", ""],
    ["reasoning_effort", "high"],
    ["review_reasoning_effort", ""],
    ["max_usd", "2.75"],
  ];
  const priceList = view.querySelector('[data-list="prices"]'),
    added = [];
  priceList.lastElementChild = new Surface();
  priceList.insertAdjacentHTML = (_where, html) => {
    added.push(html);
    form.entries.push(["price.model", html.match(/option value="([^"]+)" selected/)[1]]);
  };
  await go("settings");
  await wait(() => pickers.innerHTML.includes("Test Writer"));
  assert.deepEqual(modelRequests(), [["POST", "/api/research/models", "{}"]]);
  assert.match(view.innerHTML, /<select name="model"/);
  assert.match(pickers.innerHTML, /value="high" selected/);
  await click("fill-prices");
  assert.equal(added.length, 1);
  assert.match(added[0], /<select name="price.model" required>/);
  assert.match(added[0], /value="test-writer" selected/);
  form.entries[1][1] = "test-reader";
  handlers.get("change")({ target: { name: "review_model", form } });
  assert.match(pickers.innerHTML, /独立审稿模型的目录未列出/);
  form.entries[3][1] = "low";
  handlers.get("change")({ target: { name: "review_reasoning_effort", form } });
  assert.doesNotMatch(pickers.innerHTML, /独立审稿模型的目录未列出/);
  await click("fill-prices");
  await click("fill-prices");
  assert.equal(added.length, 2);
  assert.match(added[1], /value="test-reader" selected/);
  let release;
  holdModels = new Promise(resolve => {
    release = resolve;
  });
  await click("refresh-models");
  assert.match(pickers.innerHTML, /正在读取/);
  assert.equal(modelRequests()[1][2], '{"refresh":true}');
  form.entries[2][1] = "-";
  release();
  await wait(() => !pickers.innerHTML.includes("正在读取"));
  assert.match(pickers.innerHTML, /value="-" selected/);
  assert.match(pickers.innerHTML, /value="test-reader" selected/);
  assert.equal(form.entries[4][1], "2.75");
  assert.equal(added.length, 2);
  assert.deepEqual(roles, []);
  await go("overview");
  await go("settings");
  assert.match(view.innerHTML, /Test Reader/);
  assert.equal(modelRequests().length, 2);
  modelsOffline = true;
  await click("refresh-models");
  assert.match(pickers.innerHTML, /读取失败.*Offline &lt;fixture&gt;/);
  assert.match(pickers.innerHTML, /Test Writer/);
  assert.match(pickers.innerHTML, /value="test-reader" selected/);
  modelsOffline = false;
  holdModels = new Promise(resolve => {
    release = resolve;
  });
  await click("refresh-models");
  await go("overview");
  const before = view.innerHTML,
    detached = pickers.innerHTML;
  release();
  await delay(5);
  assert.equal(view.innerHTML, before);
  assert.equal(pickers.innerHTML, detached);
  await go("settings");
  assert.match(view.innerHTML, /Test Reader/);
  assert.doesNotMatch(view.innerHTML, /读取失败|正在读取模型目录/);
  assert.equal(modelRequests().length, 4);
  assert.match(guide.innerHTML, /价格未核实/);
  form.entries[0][1] = "gpt-6.3-astra";
  form.entries[1][1] = "";
  handlers.get("change")({ target: { name: "model", form } });
  assert.match(guide.innerHTML, /Standard · 自动匹配/);
  assert.match(guide.innerHTML, /研究与写作、独立审稿/);
  assert.match(guide.innerHTML, /\$8\.00 \/ \$40\.00 \/ \$0\.40/);
  assert.match(guide.innerHTML, /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
  assert.doesNotMatch(guide.innerHTML, /fill-standard|price\.model/);
  await click("fill-prices");
  assert.equal(added.length, 2);
  form.entries[1][1] = "gpt-6.2-sol";
  handlers.get("change")({ target: { name: "review_model", form } });
  assert.match(guide.innerHTML, /\$4\.00 \/ \$15\.00 \/ \$0\.20/);
  assert.match(guide.innerHTML, /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
  await click("refresh-models");
  await wait(() => !pickers.innerHTML.includes("正在读取"));
  assert.match(guide.innerHTML, /\$8\.00 \/ \$40\.00 \/ \$0\.40/);
  await click("fill-prices");
  assert.equal(added.length, 2);
  assert.equal(form.entries[4][1], "2.75");
  form.entries[0][1] = "test-writer";
  handlers.get("change")({ target: { name: "model", form } });
  assert.match(guide.innerHTML, /价格未核实/);
  assert.doesNotMatch(guide.innerHTML, /gpt-6.3-astra|\$8\.00/);
  form.entries[0][1] = "gpt-6.3-astra";
  handlers.get("change")({ target: { name: "model", form } });
  const initialFields = Object.entries({
    ...config,
    model: "gpt-6.3-astra",
    review_model: "gpt-6.2-sol",
    reasoning_effort: "low",
  }).filter(([, v]) => typeof v !== "object");
  await submit("config", [...initialFields, ...Object.entries(config.budget)]);
  const saved = JSON.parse(readFileSync(join(parent, "课题 1", "config.json"), "utf8"));
  assert.equal(saved.model, "gpt-6.3-astra", notice.innerHTML);
  assert.deepEqual(saved.prices_per_million, {});
  assert.deepEqual(saved.budget, config.budget);
  assert.deepEqual(roles, []);
  await go("overview");
  await click("run");
  await submit("run-limits", [["max_steps", 3]]);
  assert.match(panel.innerHTML, /确认启动研究/);
  assert.match(panel.innerHTML, /Standard · 自动匹配/);
  assert.match(panel.innerHTML, /\$8\.00 \/ \$40\.00 \/ \$0\.40/);
  assert.match(panel.innerHTML, /\$4\.00 \/ \$15\.00 \/ \$0\.20/);
  assert.match(panel.innerHTML, /OpenAI 官方价格/);
  await click("dismiss");
  assert.deepEqual(roles, []);
  await go("settings");
  assert.match(view.innerHTML, /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
  assert.doesNotMatch(view.innerHTML, /name="price.model"/);
  await submit("config", [
    ...initialFields,
    ...Object.entries(config.budget),
    ["price.model", "gpt-6.2-sol"],
    ["price.input", "2.5"],
    ["price.output", "10"],
    ["price.long_threshold", "272000"],
    ["price.long_input", "4"],
    ["price.long_output", "15"],
    ["price.long_cached_input", "0.20"],
  ]);
  await go("overview");
  await go("settings");
  assert.match(view.innerHTML, /当前使用自定义报价/);
  assert.match(view.innerHTML, /name="price.long_threshold"[^>]*value="272000"/);
  assert.match(view.innerHTML, /name="price.long_cached_input"[^>]*value="0.20"/);
  assert.match(view.innerHTML, /class="long-rates" open/);
  const items = Object.entries(config).filter(([k, v]) => k !== "literature_mode" && typeof v !== "object");
  for (const [model, rates] of Object.entries(config.prices_per_million)) {
    items.push(["price.model", model], ...Object.entries(rates).map(([k, v]) => ["price." + k, v]));
  }
  items.push(
    ["price.model", "gpt-6.2-sol"],
    ["price.input", "2e-1"],
    ["price.output", "10"],
    ["price.cached_input", ".20"]
  );
  await submit("config", [...items, ["literature_mode", "on_demand"], ...Object.entries(config.budget)]);
  const switched = JSON.parse(readFileSync(join(parent, "课题 1", "config.json"), "utf8"));
  assert.equal(switched.literature_mode, "on_demand");
  assert.deepEqual(switched.prices_per_million["gpt-6.2-sol"], { input: "2e-1", output: "10", cached_input: ".20" });
  await go("overview");
  await click("run");
  await submit("run-limits", [["max_steps", 3]]);
  assert.match(panel.innerHTML, /确认启动研究/);
  assert.match(panel.innerHTML, /test-writer/);
  assert.match(panel.innerHTML, /test-reader/);
  assert.ok(!panel.innerHTML.includes("secret-synthetic-token"));
  await click("dismiss");
  assert.deepEqual(roles, []);
  assert.equal(requests.filter(([, u]) => u.endsWith("/launch")).length, 0);
  await click("run");
  await submit("run-limits", [["max_steps", 3]]);
  await submit("launch", [["confirm", "on"]]);
  assert.deepEqual(roles, ["explore", "plan"]);
  assert.match(view.innerHTML, /已暂停/);
  await click("run");
  await submit("run-limits", [["max_steps", 4]]);
  assert.match(panel.innerHTML, /确认恢复研究/);
  await submit("launch", [["confirm", "on"]]);
  assert.deepEqual(roles, ["explore", "plan", "prove", "referee", "prior_review", "write"]);
  await go("claims");
  assert.match(view.innerHTML, /证明依赖/);
  assert.match(view.innerHTML, /复核通过/);
  assert.match(view.innerHTML, /<math/);
  await click("claim", "T");
  assert.match(panel.innerHTML, /当前推导/);
  await click("dismiss");
  await go("reviews");
  assert.match(view.innerHTML, /量词 ✓/);
  assert.match(view.innerHTML, /文献溯源 · 1 \/ 1/);
  assert.match(view.innerHTML, /无登记引文/);
  await go("usage");
  await click("call", "5");
  assert.match(panel.innerHTML, /结构化返回/);
  assert.match(panel.innerHTML, /与记账额一致/);
  assert.match(panel.innerHTML, /依据本次调用时保存的单价/);
  assert.match(panel.innerHTML, /普通输入 = 总输入 − 缓存命中读取/);
  assert.match(panel.innerHTML, /每百万 tokens 单价（美元）/);
  assert.match(panel.innerHTML, /统一单价 · 本次/);
  assert.match(panel.innerHTML, /分项合计（未取整）/);
  assert.equal(panel.innerHTML.split('<ul class="cost-lines">')[1].split("</ul>")[0].match(/<li>/g).length, 5);
  await click("dismiss");
  await go("versions");
  await submit("diff", [
    ["first", 2],
    ["second", 3],
  ]);
  assert.match(panel.innerHTML, /class="add"/);
  await click("dismiss");
  await go("paper");
  assert.match(view.innerHTML, /候选稿/);
  assert.ok(!view.innerHTML.includes('data-action="accept"'));
  await click("report");
  assert.match(panel.innerHTML, /阶段报告/);
  await click("dismiss");
  const n = requests.length;
  await poll();
  assert.equal(requests.length, n + 1);
  assert.ok(requests.at(-1)[1].endsWith("/activity"));
  // Change only the execution provider at the existing writing checkpoint.
  await go("settings");
  assert.match(view.innerHTML, /name="provider" value="codex"/);
  const toSubscription = [
    ...Object.entries({ ...switched, provider: "codex" }).filter(([, v]) => typeof v !== "object"),
    ["max_calls", switched.budget.max_calls],
    ["max_tokens", switched.budget.max_tokens],
  ];
  form.entries = toSubscription;
  handlers.get("change")({ target: { name: "provider", value: "codex", form } });
  await wait(() => pickers.innerHTML.includes("Codex 账户用量"));
  assert.equal(modelRequests().at(-1)[2], '{"provider":"codex"}');
  assert.match(pickers.innerHTML, /25%/);
  assert.doesNotMatch(pickers.innerHTML, /gpt-6.3-astra/);
  await submit("config", toSubscription);
  assert.deepEqual(JSON.parse(readFileSync(join(parent, "课题 1", "config.json"), "utf8")), {
    ...switched,
    provider: "codex",
  });
  assert.equal(roles.length, 6);
  await go("overview");
  await click("run");
  await submit("run-limits", [["max_steps", 1]]);
  assert.match(panel.innerHTML, /确认恢复研究[^]*Codex 订阅/);
  assert.doesNotMatch(panel.innerHTML, /OpenAI 官方价格/);
  await submit("launch", [["confirm", "on"]]);
  assert.equal(roles.at(-1), "paper_review");
  await go("usage");
  await click("call", "7");
  assert.match(panel.innerHTML, /本次订阅用量/);
  assert.doesNotMatch(panel.innerHTML, /每百万 tokens 单价/);
  await click("dismiss");
  await click("call", "5");
  assert.match(panel.innerHTML, /与记账额一致/);
  await click("dismiss");
  // A fresh route must not inherit any File objects from the previous project.
  loc.hash = "#new";
  win.dispatchEvent(new Event("hashchange"));
  await wait(() => view.innerHTML.includes('data-form="create"'));
  const fields = { topic: new Surface(), goal: new Surface() };
  const question = new File(["Investigate."], "question.md");
  handlers.get("change")({
    target: {
      name: "problem",
      files: [question],
      form: { dataset: { form: "create" }, elements: { namedItem: k => fields[k] } },
    },
  });
  await wait(() => !body["aria-busy"]);
  assert.equal(fields.goal.value, "Investigate.");
  assert.match(staged.innerHTML, /1 个文件/);
  const dest = {
    name: "refs",
    multiple: true,
    matches: () => false,
    dispatchEvent() {
      handlers.get("change")({ target: this });
    },
  };
  const box = new Surface();
  box.children.set("input", dest);
  handlers.get("drop")({
    target: { closest: () => box },
    preventDefault() {},
    dataTransfer: { types: ["Files"], files: [question, new File(["notes"], "notes.txt")] },
  });
  await wait(() => !body["aria-busy"]);
  assert.match(staged.innerHTML, /2 个文件/);
  await submit("create", [
    ["mode", "direct"],
    ["path", join(parent, "second")],
    ["topic", fields.topic.value],
    ["goal", fields.goal.value],
  ]);
  assert.deepEqual(readdirSync(join(parent, "second", "ref")).sort(), ["notes.txt", "question.md"]);
  assert.equal(requests.filter(([, u]) => u.endsWith("/launch")).length, 3);

  // The offline backend's generated note matches the ordinary literature
  // fixture. Stop after reading, before the independent source review.
  const note = readFileSync(join(parent, "note.txt"));
  await click("source");
  await submit(
    "source",
    [
      ["id", "Note"],
      ["allow_api", "on"],
      ["title", "Synthetic Note"],
      ["authors", "A. Example"],
      ["year", "2020"],
      ["version", "v1"],
    ],
    { "source-file": { files: [new File([note], "note.txt")] } }
  );
  await go("settings");
  await submit("config", [...items, ["literature_mode", "exhaustive"], ...Object.entries(config.budget)]);
  await go("overview");
  await click("run");
  await submit("run-limits", [["max_steps", 2]]);
  await submit("launch", [["confirm", "on"]]);
  assert.equal(roles.at(-1), "literature");
  const evidenceFields = (html, status, relation) => {
    const text = html.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ");
    const expected = "核实状态 " + status + " 适用关系 " + relation;
    assert.ok(text.includes(expected), "Missing evidence labels " + expected);
  };
  const card = id => view.innerHTML.split(`id="evidence-${id}"`)[1].split("</article>")[0];
  const evidenceOrder = () =>
    assert.deepEqual(
      [...view.innerHTML.matchAll(/id="evidence-(E\d+)"/g)].map(match => match[1]),
      Array.from({ length: 10 }, (_, i) => "E" + (i + 1))
    );
  await go("sources");
  evidenceOrder();
  evidenceFields(card("E1"), "未核实", "初判 · 可直接引用");
  evidenceFields(card("E2"), "未核实", "尚未判定");
  const beforeLocation = requests.length;
  await click("evidence", "E2");
  assert.match(panel.innerHTML, /<mark>The sum of two even integers is even\.<\/mark>/);
  assert.match(panel.innerHTML, /定位操作不改变核实状态/);
  evidenceFields(panel.innerHTML, "未核实", "尚未判定");
  await click("dismiss");
  evidenceFields(card("E2"), "未核实", "尚未判定");
  assert.equal(requests.length, beforeLocation + 1);
  assert.equal(requests.at(-1)[0], "GET");
  assert.match(requests.at(-1)[1], /\/pages\/\d+\/Note$/);
  // Independent review of E1 must not change E2, even for the same passage.
  await go("overview");
  await click("run");
  await submit("run-limits", [["max_steps", 2]]);
  await submit("launch", [["confirm", "on"]]);
  assert.equal(roles.at(-1), "source_review");
  await go("sources");
  evidenceOrder();
  evidenceFields(card("E1"), "已核实", "可直接引用");
  evidenceFields(card("E2"), "未核实", "尚未判定");
  const last = card("E10").match(/data-action="evidence" data-id="([^"]+)"/)?.[1];
  assert.equal(last, "E10");
  await click("evidence", last);
  assert.match(panel.innerHTML, /<mark>Lemma 1\. The sum of two even integers is even\.<\/mark>/);
  evidenceFields(panel.innerHTML, "未核实", "尚未判定");
  await click("dismiss");
  await click("evidence", "E1");
  evidenceFields(panel.innerHTML, "已核实", "可直接引用");
  await click("dismiss");

  // Start with the same topic but an older author brief, without a model lock.
  const pilot = JSON.parse(
    readFileSync(new URL("../../examples/research/nonlocal-continuity.json", import.meta.url), "utf8")
  );
  loc.hash = "#new";
  win.dispatchEvent(new Event("hashchange"));
  await wait(() => view.innerHTML.includes('data-form="create"'));
  const pilotDir = join(parent, "pilot"),
    oldGoal = "Check continuity for the original question.";
  const oldFields = [
    ["topic", pilot.topic],
    ["goal", oldGoal],
    ["cases.id", "reaction"],
    ["cases", "Keep this check."],
  ];
  await submit("create", [["mode", "direct"], ["path", pilotDir], ...oldFields]);
  await go("brief");
  const diskBrief = () => JSON.parse(readFileSync(join(pilotDir, "brief.json"), "utf8"));
  const original = diskBrief(),
    beforeDraft = requests.length;
  assert.ok(!original.model_tex);
  form.dataset.form = "brief";
  form.entries = oldFields;
  form.reportValidity = () => true;
  form.elements = { namedItem: () => new Surface() };
  const draft = new Surface();
  ids.set("brief-fields", draft);
  await click("preview-model");
  assert.ok(panel.open && panel.innerHTML.includes(pilot.model_tex));
  assert.equal(draft.outerHTML, undefined);
  await click("apply-model");
  assert.ok(!panel.open);
  assert.equal(requests.length, beforeDraft);
  // Read the fields rendered by the controller, including repeated mapped rows.
  const controls =
    /<input type="text" name="([^"]+)"[^>]*value="([^"]*)"|<textarea name="([^"]+)"[^>]*>([^<]*)<\/textarea>/g;
  form.entries = [...draft.outerHTML.matchAll(controls)].map(([, key, value, area, text]) => [
    key ?? area,
    (value ?? text).replaceAll("&gt;", ">").replaceAll("&lt;", "<").replaceAll("&amp;", "&"),
  ]);
  win.confirm = () => false;
  await submit("brief", form.entries);
  assert.equal(requests.length, beforeDraft);
  assert.deepEqual(diskBrief(), original);
  win.confirm = () => true;
  await submit("brief", form.entries);
  const pilotSaved = diskBrief();
  assert.equal(pilotSaved.goal, oldGoal);
  assert.equal(pilotSaved.model_tex, pilot.model_tex);
  assert.equal(pilotSaved.cases.genuine, pilot.cases.genuine);
  assert.equal(pilotSaved.cases.reaction, "Keep this check.\n" + pilot.cases.reaction);
  assert.equal(pilotSaved.definitions.PeriodicModel, pilot.definitions.PeriodicModel);
  const posts = requests.slice(beforeDraft).filter(([method]) => method === "POST");
  assert.equal(posts.length, 1);
  assert.match(posts[0][1], /\/brief$/);
  assert.equal(JSON.parse(posts[0][2]).accept_goal, true);
  assert.ok(requests.every(([, u]) => u.startsWith("/api/research")));
});
