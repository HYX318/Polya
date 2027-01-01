// Exercise the actual app module and HTTP handlers without a browser or a TCP
// listener. Only the element surface and transport are substituted here.
// tests/e2e/browser.e2e.cjs separately covers browser layout, scroll and focus.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";

class Element extends EventTarget {
  value = "";
  innerHTML = "";
  textContent = "";
  open = false;
  options = [{}, {}];
  classList = {
    toggle() {},
    contains() {
      return false;
    },
  };
  style = { setProperty() {} };
  querySelectorAll() {
    return [];
  }
  querySelector() {
    return new Element();
  }
  insertAdjacentHTML(position, text) {
    assert.equal(position, "beforeend");
    this.innerHTML += text;
  }
  focus() {}
  setSelectionRange(a, b) {
    this.selectionStart = a;
    this.selectionEnd = b;
  }
  removeAttribute() {}
  showModal() {
    this.open = true;
  }
  close(value) {
    this.returnValue = value;
    this.open = false;
    this.dispatchEvent(new Event("close"));
  }
}
function storage() {
  const map = new Map();
  return { getItem: k => map.get(k), setItem: (k, v) => map.set(k, v), removeItem: k => map.delete(k) };
}

test("editor, HTTP handler and journal perform one-click preview, explicit write, undo and no-op", async t => {
  const backend = spawn(process.env.PYTHON || "python3", ["-B", "-m", "tests.integration.editor_backend"], {
    cwd: new URL("../../", import.meta.url),
    stdio: ["pipe", "pipe", "inherit"],
  });
  const done = new Promise(resolve => backend.on("exit", resolve));
  t.after(async () => {
    backend.stdin.end();
    assert.equal(await done, 0);
  });
  const pending = [],
    requests = [];
  const responses = createInterface({ input: backend.stdout });
  responses.on("line", line => pending.shift()(JSON.parse(line)));
  const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
  const ids = new Map(
    Array.from(read("../../web/static/index.html").matchAll(/<[^>]*\sid="([^"]+)"[^>]*>/g), ([tag, id]) => [
      id,
      Object.assign(new Element(), { hidden: /\shidden/.test(tag), disabled: /\sdisabled/.test(tag) }),
    ])
  );
  function el(id) {
    assert.ok(ids.has(id), "missing #" + id);
    return ids.get(id);
  }
  const events = new Map();
  let tick;
  const realTimeout = setTimeout;
  Object.assign(globalThis, {
    window: new EventTarget(),
    HTMLElement: Element,
    getComputedStyle: () => ({ lineHeight: "20px" }),
    sessionStorage: storage(),
    localStorage: storage(),
    setInterval: fn => {
      tick = fn;
    },
    setTimeout: (fn, ms) => realTimeout(fn, ms).unref(),
    ResizeObserver: class {
      observe() {}
    },
    MutationObserver: class {
      observe() {}
    },
    document: {
      compatMode: "CSS1Compat",
      getElementById: el,
      fonts: { ready: Promise.resolve() },
      addEventListener: (name, fn) => events.set(name, fn),
    },
    fetch: async (url, { method, headers, body = "" }) => {
      requests.push({ url, method, body: body && JSON.parse(body) });
      const reply = new Promise(resolve => pending.push(resolve));
      backend.stdin.write(JSON.stringify([url, method, headers["X-Polya-Token"] || "", body]) + "\n");
      const [status, payload] = await reply;
      return { ok: status === 200, status, json: async () => payload };
    },
  });
  const click = dataset => events.get("click")({ target: { closest: () => ({ dataset }) } });
  const waitFor = async test => {
    for (let i = 0; i < 250; i++) {
      if (await test()) return;
      await delay(10);
    }
    assert.fail("Timed out waiting for " + test + " · " + el("notice").textContent);
  };
  await import("../../web/static/app.js");
  await waitFor(() => tick && !el("example").disabled);
  const finish = () =>
    waitFor(async () => {
      await tick();
      return !el("draft-pane").innerHTML.includes("正在润色");
    });
  await el("example").onclick();
  const draft = el("draft-pane");
  const starts = () => requests.filter(r => r.url.endsWith("/tasks") && r.method === "POST");
  assert.equal(starts().length, 1, el("notice").textContent);
  assert.equal(starts()[0].body.mode, "polish");
  assert.equal(starts()[0].body.provider, "demo");
  assert.equal(starts()[0].body.web_search, false);
  assert.equal(draft.hidden, false);
  assert.equal(el("setup").hidden, true);
  await finish();
  assert.match(draft.innerHTML, /润色前/);
  assert.match(draft.innerHTML, /single index/);
  assert.match(draft.innerHTML, /润色后/);
  assert.equal(draft.innerHTML.match(/<math\b/g).length, 50);
  assert.doesNotMatch(draft.innerHTML, /问题|复核|severity|审稿/);
  assert.match(draft.innerHTML, /<mark>/);
  click({ action: "toggle-highlight" });
  await waitFor(() => !draft.innerHTML.includes("<mark>"));
  const original = read("../../examples/dini/main.tex");
  const after = read("../../examples/dini/after.tex").trim();
  assert.equal(el("editor").value, original);
  click({ action: "apply-picked" });
  await waitFor(() => el("dialog").open);
  el("dialog").close("cancel");
  await delay(10);
  assert.equal(el("editor").value, original);
  assert.equal(requests.filter(r => r.url.endsWith("/apply")).length, 0);
  click({ action: "apply-picked" });
  await waitFor(() => el("dialog").open);
  el("dialog").close("write");
  await waitFor(() => el("notice").textContent.includes("已写回润色稿"));
  assert.equal(el("editor").value, original.replace(/\\begin\{proof\}[\s\S]*?\\end\{proof\}/, after));
  click({ nav: "history" });
  await waitFor(() => el("navlist").innerHTML.includes('data-action="undo-change"'));
  const id = el("navlist").innerHTML.match(/data-action="undo-change" data-id="([^"]+)"/)[1];
  click({ action: "undo-change", id });
  await waitFor(() => el("notice").textContent.includes("已撤销此修改"));
  assert.equal(el("editor").value, original);
  assert.match(draft.innerHTML, /已撤销写回/);
  await el("home").onclick();
  await el("multi-example").onclick();
  click({ action: "claim", id: "lem:inner-order" });
  await waitFor(() => !el("start").disabled && el("part").value === "proof");
  el("instructions").value = "不要写回。";
  el("instructions").oninput();
  await el("start").onclick();
  await finish();
  assert.match(draft.innerHTML, /仅预览/);
  assert.doesNotMatch(draft.innerHTML, /apply-picked/);
  click({ action: "claim", id: "rem:limits" });
  await waitFor(() => !el("start").disabled && el("part").value === "statement");
  await el("start").onclick();
  await finish();
  assert.match(draft.innerHTML, /没有对应的离线改稿/);
  assert.doesNotMatch(draft.innerHTML, /draft-column|写回润色稿|问题/);
  assert.equal(starts().length, 3);
  assert.equal(requests.filter(r => r.url.endsWith("/apply")).length, 1);
  assert.equal(requests.filter(r => r.url.endsWith("/feedback")).length, 0);

  // Opening an ordinary paper must preselect its only proof, choose the
  // configured provider and wait for the author's click before dispatch.
  await el("home").onclick();
  const recent = el("recents").innerHTML.match(/data-recent="([^"]+)"><b>personal-copy/)[1];
  click({ recent });
  await waitFor(
    () =>
      el("project").textContent === "personal-copy" &&
      !el("start").disabled &&
      el("part").value === "proof" &&
      el("target-name").textContent.includes("Uniform limit")
  );
  assert.equal(starts().length, 3);
  assert.equal(el("provider").value, "openai");
  assert.equal(el("start").textContent, "一键润色");
  assert.match(el("read-scope").textContent, /math-writing/);
  assert.match(el("read-scope").textContent, /独立复核/);
  await el("start").onclick();
  await finish();
  assert.equal(starts().length, 4);
  assert.equal(starts().at(-1).body.consent, true);
  assert.equal(starts().at(-1).body.provider, "openai");
  assert.match(draft.innerHTML, /模拟连接中断/);
  assert.doesNotMatch(draft.innerHTML, /离线示例|draft-column|写回润色稿/);
  assert.equal(el("editor").value, read("../../examples/uniform-limit/main.tex"));
  assert.match(draft.innerHTML, /重新润色 · OpenAI API/);
  click({ action: "retry" });
  await waitFor(() => !draft.innerHTML.includes("模拟连接中断"));
  await finish();
  const retries = requests.filter(r => r.url.endsWith("/retry"));
  assert.equal(retries.length, 1);
  assert.deepEqual(retries[0].body, { mode: "polish", web_search: false, consent: true });
  assert.match(draft.innerHTML, /two outer terms/);
  assert.doesNotMatch(draft.innerHTML, /离线示例|复核|严重度|outside a neighborhood|reverses the implication/);
  assert.match(draft.innerHTML, /写回润色稿/);
  assert.equal(el("editor").value, read("../../examples/uniform-limit/main.tex"));

  // An isolated proof split over three fragments is a single local selection.
  // A clean proof needs no warnings, empty columns or write action.
  await el("home").onclick();
  click({ recent: el("recents").innerHTML.match(/data-recent="([^"]+)"><b>proof-only/)[1] });
  await waitFor(
    () =>
      el("project").textContent === "proof-only" &&
      !el("start").disabled &&
      el("part").hidden &&
      el("target-name").textContent === "证明"
  );
  assert.equal(starts().length, 4);
  assert.doesNotMatch(el("navlist").innerHTML, /证明归属待确认/);
  await el("start").onclick();
  await finish();
  assert.equal(starts().length, 5);
  assert.equal(starts().at(-1).body.targets.length, 3);
  assert.match(draft.innerHTML, /本次未改动原文/);
  assert.doesNotMatch(draft.innerHTML, /draft-column|写回润色稿|问题|复核/);

  // File selections never expand an input, even inside an unlabelled proof.
  click({ view: "reader" });
  const main = el("main").value;
  const option = name => el("main").innerHTML.match(new RegExp('<option value="([^"]+)">' + name + "</option>"))[1];
  const step = option("step.tex"),
    independent = option("独立.tex");
  await el("whole").onclick();
  assert.match(el("edit-scope").textContent, /main\.tex.*step\.tex/);
  await el("current-file").onclick();
  assert.match(el("target-name").textContent, /当前文件 · main\.tex/);
  assert.doesNotMatch(el("edit-scope").textContent, /step\.tex/);
  click({ nav: "files" });
  click({ action: "file", id: step });
  await waitFor(() => el("main").value === step && !el("start").disabled);
  assert.equal(el("editor").value, "Since $[0,1]$ is compact, so is $K$.");
  assert.match(el("target-name").textContent, /当前文件 · step\.tex/);
  assert.match(el("read-scope").textContent, /仅润色 step\.tex.*main\.tex/);
  await el("home").onclick();
  click({ recent: el("recents").innerHTML.match(/data-recent="([^"]+)"><b>proof-only/)[1] });
  await waitFor(() => el("project").textContent === "proof-only" && el("main").value === step && !el("start").disabled);
  assert.equal(el("draft-pane").hidden, true);
  assert.match(el("target-name").textContent, /当前文件 · step\.tex/);
  assert.equal(starts().length, 5);
  await el("start").onclick();
  await finish();
  assert.equal(starts().at(-1).body.main_id, main);
  assert.equal(starts().at(-1).body.review_scope, "selected");
  assert.equal(starts().at(-1).body.targets.length, 1);
  assert.match(draft.innerHTML, /本次未改动原文/);

  // A file outside the input chain gets an independent index and a clean
  // selection, including when switching directly from a prior comparison.
  el("main").value = independent;
  await el("main").onchange();
  assert.equal(el("main").value, independent);
  assert.equal(el("compile").disabled, true);
  assert.equal(el("draft-pane").hidden, true);
  assert.match(el("target-name").textContent, /当前文件 · 独立\.tex/);
  assert.equal(starts().length, 6);
  await el("start").onclick();
  await finish();
  assert.equal(starts().at(-1).body.main_id, independent);
  assert.equal(starts().at(-1).body.targets.length, 1);
  assert.match(draft.innerHTML, /写回润色稿/);
  assert.doesNotMatch(draft.innerHTML, /compact|closed subset/);
  click({ action: "file", id: step });
  await waitFor(() => el("main").value === step && !el("start").disabled);
  assert.match(el("read-scope").textContent, /上下文来自 main\.tex/);
  await el("home").onclick();
  await el("pick-file").onclick();
  assert.equal(el("main").value, independent);
  assert.match(el("editor").value, /It is clear that the function/);
  assert.match(el("target-name").textContent, /当前文件 · 独立\.tex/);
  assert.equal(starts().length, 7, "Selecting a file must never start a model call");

  const note = el("editor").value;
  click({ view: "source" });
  el("editor").value += "\nunsaved";
  el("editor").oninput();
  assert.equal(el("current-file").disabled, true);
  el("main").value = step;
  const switching = el("main").onchange();
  await waitFor(() => el("dialog").open);
  el("dialog").close("cancel");
  await switching;
  assert.equal(el("editor").value, note + "\nunsaved");
  assert.equal(el("main").value, independent);
  assert.match(el("target-name").textContent, /独立\.tex/);
  assert.equal(starts().length, 7);
});
