// Real HTTP, installed browser, demo provider, temporary manuscript and real TeX.
const assert = require("node:assert/strict");
const { execFileSync, spawn } = require("node:child_process");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const { chromium } = require(require.resolve("playwright", { paths: [path.resolve(__dirname, "../../web")] }));

// Use disposable copies and fail closed if an action ever selects a live model.
async function checkResearch(page, url, temp) {
  const directory = [];
  await page.route("**/api/research/models", route => {
    const request = route.request();
    directory.push([request.method(), request.postDataJSON()]);
    return route.fulfill({
      json: {
        models: [
          {
            id: "test-writer",
            label: "Test Writer",
            efforts: ["low", "high"],
            default_effort: "low",
            cli: true,
            api: true,
          },
          { id: "test-reader", label: "Test Reader", efforts: ["low"], default_effort: "low", cli: true, api: true },
          { id: "gpt-6.2-sol", label: "gpt-6.2-sol", efforts: [], default_effort: null, cli: false, api: true },
          { id: "gpt-6.3-astra", label: "Astra", efforts: ["low"], default_effort: "low", cli: true, api: true },
          { id: "test-unknown", label: "Unknown", efforts: [], default_effort: null, cli: false, api: true },
        ],
        api_source: "live",
        cli_source: "live",
        notices: [],
        defaults: { model: "", review_model: "", reasoning_effort: null, review_reasoning_effort: null },
      },
    });
  });
  await page.goto(url);
  await page.locator('a[href="/research.html#new"]').click();
  const create = page.locator('form[data-form="create"]');
  await create.waitFor();
  assert.equal(await create.locator('[name="path"]').inputValue(), "");
  await create.locator('[name="path"]').fill(temp);
  await create.locator('[name="child"]').fill("offline research");
  await create.locator('[name="problem"]').setInputFiles({
    name: "问题.md",
    mimeType: "text/markdown",
    buffer: Buffer.from("Check a claim without assuming it is true."),
  });
  await page.waitForFunction(() => document.querySelector('[name="goal"]').value.startsWith("Check a claim"));
  assert.equal(await create.locator('[name="topic"]').inputValue(), "问题");
  await create.getByRole("button", { name: "移除 问题.md" }).click();
  for (const folder of ["draft A", "draft B"]) {
    const src = path.join(temp, folder, "draft.tex");
    await fs.mkdir(path.dirname(src));
    await fs.writeFile(src, folder);
    await create.locator('[name="refs"]').setInputFiles(src);
    await page.waitForFunction(() => !document.body.hasAttribute("aria-busy"));
  }
  assert.equal(await create.locator("#pending-refs li").count(), 2);
  await create.locator('[data-action="add-row"][data-id="constraints"]').click();
  await create.locator('[name="constraints"]').fill("Never change inputs silently.");
  await create.locator("button[type=submit]").click();
  const docs = page.locator(".document-row");
  const first = docs.filter({ hasText: "draft.tex" });
  await first.waitFor();
  assert.equal(await docs.count(), 2);
  assert.equal(await page.locator('[data-action="source-ref"]').count(), 0);
  assert.equal(await first.locator('[download="draft.tex"]').count(), 1);
  await first.locator('[data-action="source"]').click();
  assert.match(await page.locator("#panel").innerText(), /draft.tex/);
  assert.equal(await page.locator('#panel [name="allow_api"]').isChecked(), false);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "上传原文" }).click();
  const add = page.locator('form[data-form="source"]');
  assert.equal(await add.locator("[required]").count(), 0);
  assert.equal(await add.locator('[name="title"]').isVisible(), false);
  await add.locator('[name="source-file"]').setInputFiles({
    name: "note.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Only the local author may inspect this page."),
  });
  assert.ok(!(await add.locator('[name="allow_api"]').isChecked()));
  await add.locator("button[type=submit]").click();
  await docs.filter({ hasText: "note.txt" }).locator('[data-action="pages"]').click();
  await page.locator("#panel[open]").waitFor();
  assert.match(await page.locator("#panel").innerText(), /Only the local author/);
  await page.keyboard.press("Escape");
  await page.locator('a[href$="/settings/setup"]').click();
  const config = page.locator('form[data-form="config"]');
  assert.equal(await config.locator('[name="max_calls"]').inputValue(), "0");
  const writer = config.locator('select[name="model"]'),
    reader = config.locator('select[name="review_model"]');
  const effort = config.locator('select[name="reasoning_effort"]');
  const reviewEffort = config.locator('select[name="review_reasoning_effort"]');
  await writer.selectOption("test-writer");
  await effort.selectOption("high");
  await writer.selectOption("test-reader");
  assert.equal(await effort.locator('option[value="high"]').count(), 0);
  assert.equal(await effort.inputValue(), "-");
  await writer.selectOption("test-writer");
  await effort.selectOption("high");
  const fill = config.locator('[data-action="fill-prices"]'),
    prices = config.locator('select[name="price.model"]');
  await fill.click();
  assert.equal(await prices.count(), 1);
  await reader.selectOption("test-reader");
  assert.equal(await reviewEffort.locator('option[value="high"]').count(), 0);
  await reviewEffort.selectOption("low");
  await fill.click();
  await fill.click();
  assert.equal(await prices.count(), 2);
  for (const input of await config.locator('[name="price.input"],[name="price.output"]').all()) await input.fill("2.5");
  await config.locator('[name="max_tokens"]').fill("9876");
  await config.locator('[data-action="refresh-models"]').click();
  await config.locator('[data-action="refresh-models"]:enabled').waitFor();
  assert.equal(await config.locator('[name="max_tokens"]').inputValue(), "9876");
  assert.equal(await config.locator('[name="price.output"]').last().inputValue(), "2.5");
  assert.equal(await prices.first().inputValue(), "test-writer");
  assert.equal(await prices.last().inputValue(), "test-reader");
  assert.equal(await effort.inputValue(), "high");
  assert.equal(await reviewEffort.inputValue(), "low");
  assert.deepEqual(directory, [
    ["POST", {}],
    ["POST", { refresh: true }],
  ]);
  const guide = config.locator("#price-guide");
  await writer.selectOption("gpt-6.3-astra");
  await reader.selectOption("");
  assert.match(await guide.innerText(), /\$8\.00 \/ \$40\.00 \/ \$0\.40/);
  assert.match(await guide.innerText(), /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
  assert.equal(await guide.locator(".rate-sheet").count(), 1);
  assert.equal(await guide.locator("input,select").count(), 0);
  await fill.click();
  assert.equal(await prices.count(), 2);
  await writer.selectOption("test-unknown");
  assert.match(await guide.innerText(), /价格未核实/);
  assert.doesNotMatch(await guide.innerText(), /\$8\.00/);
  await writer.selectOption("gpt-6.3-astra");
  await reader.selectOption("gpt-6.2-sol");
  assert.equal(await guide.locator(".rate-sheet").count(), 2);
  assert.match(await guide.innerText(), /\$4\.00 \/ \$15\.00 \/ \$0\.20/);
  await fill.click();
  assert.equal(await prices.count(), 2);
  await config.locator('[data-action="add-price"]').click();
  await prices.last().selectOption("gpt-6.2-sol");
  const sol = config.locator(".prices").last();
  await sol.locator('[name="price.input"]').fill("3");
  await sol.locator('[name="price.output"]').fill("11");
  await config.locator("button[type=submit]").click();
  await page.locator("#notice").filter({ hasText: "请补齐长档" }).waitFor();
  await sol.locator('[name="price.long_threshold"]').fill("272000");
  await sol.locator('[name="price.long_input"]').fill("5");
  await sol.locator('[name="price.long_output"]').fill("19.5");
  assert.match(await guide.innerText(), /\$5\.00 \/ \$19\.50 \/ 按输入价估算/);
  await sol.locator('[data-action="drop-row"]').click();
  assert.match(await guide.innerText(), /\$4\.00 \/ \$15\.00 \/ \$0\.20/);
  assert.equal(await prices.count(), 2);
  assert.equal(await config.locator('[name="price.output"]').first().inputValue(), "2.5");
  assert.equal(await config.locator('[name="max_tokens"]').inputValue(), "9876");
  await config.locator("button[type=submit]").click();
  await page.locator('nav [aria-current="page"][href$="/overview"]').waitFor();
  await page.getByText("启动前检查", { exact: true }).first().waitFor();
  assert.equal(await page.locator('[data-action="run"]').count(), 0);
  const workspace = path.join(temp, "offline research");
  const saved = JSON.parse(await fs.readFile(path.join(workspace, "config.json"), "utf8"));
  assert.equal(saved.model, "gpt-6.3-astra");
  assert.equal(saved.review_model, "gpt-6.2-sol");
  assert.equal(saved.reasoning_effort, "");
  assert.equal(saved.review_reasoning_effort, "");
  assert.equal(saved.budget.max_tokens, 9876);
  assert.equal(saved.prices_per_million["test-reader"].output, "2.5");
  assert.deepEqual(Object.keys(saved.prices_per_million).sort(), ["test-reader", "test-writer"]);
  assert.deepEqual((await fs.readdir(path.join(workspace, "ref"))).sort(), ["draft (2).tex", "draft.tex"]);
  assert.equal(await fs.readFile(path.join(workspace, "ref", "draft (2).tex"), "utf8"), "draft B");
  assert.equal(await fs.readFile(path.join(temp, "draft A", "draft.tex"), "utf8"), "draft A");
  assert.deepEqual(JSON.parse(await fs.readFile(path.join(workspace, "brief.json"), "utf8")).constraints, [
    "Never change inputs silently.",
  ]);
  for (const width of [1440, 820, 390, 320]) {
    await page.setViewportSize({ width, height: 860 });
    for (const key of ["overview", "brief", "sources", "claims", "reviews", "paper", "versions", "usage", "settings"]) {
      await page.locator('nav a[href$="/' + key + '"]').click();
      await page.locator('nav [aria-current="page"][href$="/' + key + '"]').waitFor();
      if (key === "settings") {
        assert.match(await guide.innerText(), /\$16\.00 \/ \$60\.00 \/ \$0\.80/);
        assert.match(await guide.innerText(), /\$4\.00 \/ \$15\.00 \/ \$0\.20/);
        assert.equal(await page.locator('select[name="model"]').inputValue(), "gpt-6.3-astra");
      }
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      assert.ok(overflow <= 1, key + " overflows at width " + width + " by " + overflow + "px");
    }
  }
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.locator(".wordmark").click();
  await page.locator(".recent-item").first().waitFor();
  await page.locator('a[href="#open"]').click();
  const open = page.locator('form[data-form="open"]');
  await open.locator('[name="path"]').fill(workspace);
  await open.locator('button[type="submit"]').click();
  await page.locator('nav [aria-current="page"][href$="/overview"]').waitFor();
  await page.locator(".report-button").click();
  assert.match(await page.locator(".report-text").innerText(), /API 调用 0 次/);
  await page.keyboard.press("Escape");
}

async function checkColumns(page) {
  const draft = page.locator("#draft-pane");
  const left = draft.locator("article.original");
  const right = draft.locator("article.polished");
  await left.waitFor();
  await right.waitFor();
  assert.match(await left.innerText(), /rigorous and\s+systematic manner/);
  assert.match(await right.innerText(), /single index/);
  assert.equal(await left.locator("math").count(), 25);
  assert.equal(await right.locator("math").count(), 25);
  assert.equal(await draft.locator("math mark, mark math, .math-fallback, input[type=checkbox]").count(), 0);
  assert.equal(await page.locator("#results, #review, [data-issue], #web-search").count(), 0);
  assert.equal(await page.locator("#setup").isVisible(), false);
  const [a, b] = await Promise.all([left.boundingBox(), right.boundingBox()]);
  assert.ok(a && b && b.x >= a.x + a.width - 1);
  await draft.locator(".paper-display[data-spaced]").first().waitFor({ state: "attached" });
  assert.ok(await draft.locator("mark").count());
}

async function run() {
  const root = path.resolve(__dirname, "../..");
  const temp = await fs.mkdtemp(path.join(os.tmpdir(), "polya-browser-"));
  let stderr = "";
  const server = spawn(
    process.env.PYTHON || "python3",
    ["-B", "polya.py", "--data", temp, "--port", "0", "--no-browser"],
    { cwd: root, stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, OPENAI_API_KEY: "" } }
  );
  server.stderr.on("data", chunk => {
    stderr += chunk.toString();
  });
  let browser;
  try {
    const url = await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("Local service did not start. " + stderr)), 15000);
      readline.createInterface({ input: server.stdout }).on("line", line => {
        const match = line.match(/http:\/\/127\.0\.0\.1:\d+/);
        if (match) {
          clearTimeout(timer);
          resolve(match[0]);
        }
      });
      server.once("exit", code => {
        clearTimeout(timer);
        reject(new Error("Server exit " + code + ": " + stderr));
      });
      server.once("error", reject);
    });
    const reopened = execFileSync(
      process.env.PYTHON || "python3",
      ["-B", "polya", "--data", temp, "--research", "--no-browser"],
      { cwd: root, encoding: "utf8", timeout: 10000, env: { ...process.env, OPENAI_API_KEY: "" } }
    );
    assert.ok(reopened.includes(url + "/research.html") && reopened.includes(String(server.pid)), reopened);
    browser = await chromium.launch(
      process.env.POLYA_BROWSER_CHANNEL ? { channel: process.env.POLYA_BROWSER_CHANNEL } : {}
    );
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, locale: "zh-CN" });
    const errors = [];
    const writebacks = [],
      starts = [];
    page.on("pageerror", e => errors.push(String(e)));
    await page.route("**/api/**", async route => {
      const req = route.request(),
        url = new URL(req.url());
      if (url.pathname.startsWith("/api/research/") && /\/(prepare|launch)$/.test(url.pathname)) {
        errors.push("Unexpected research launch");
        return route.abort();
      }
      if (req.method() === "POST" && url.pathname.endsWith("/tasks")) {
        const body = req.postDataJSON();
        if (body.provider !== "demo") {
          errors.push("Unexpected live request");
          return route.abort();
        }
        starts.push(body);
      }
      if (req.method() === "POST" && url.pathname.endsWith("/apply")) writebacks.push(req.postDataJSON());
      return route.continue();
    });
    const paper = path.join(temp, "examples", "dini", "main.tex");
    await checkResearch(page, url, temp);
    const original = await fs.readFile(paper, "utf8");
    const after = (await fs.readFile(path.join(root, "examples", "dini", "after.tex"), "utf8")).trim();
    const draft = page.locator("#draft-pane"),
      dialog = page.locator("#dialog[open]");
    await page.goto(url);
    await page.locator("#example").click();
    await checkColumns(page);
    assert.equal(starts.length, 1);
    assert.equal(starts[0].mode, "polish");
    assert.equal(starts[0].web_search, false);
    assert.equal(starts[0].targets.length, 1);
    assert.equal(await fs.readFile(paper, "utf8"), original);
    const toggle = draft.locator('[data-action="toggle-highlight"]');
    await toggle.click();
    assert.equal(await draft.locator("mark, .paper-display[data-spaced]").count(), 0);
    assert.equal(await draft.locator("math").count(), 50);
    await toggle.click();
    await page.reload();
    await checkColumns(page);
    assert.equal(starts.length, 1, "Restoring the comparison should not start another job");
    await page.setViewportSize({ width: 390, height: 844 });
    const [a, b] = await Promise.all([
      draft.locator(".original").boundingBox(),
      draft.locator(".polished").boundingBox(),
    ]);
    assert.ok(a && b && b.y >= a.y + a.height - 1);
    await draft.locator("[data-spaced]").first().waitFor({ state: "detached" });
    assert.ok(await draft.isVisible());
    await page.setViewportSize({ width: 1440, height: 960 });
    const apply = draft.locator('[data-action="apply-picked"]');
    await apply.click();
    await dialog.waitFor();
    assert.match(await dialog.innerText(), /main\.tex/);
    await dialog.locator('[data-value="cancel"]').click();
    assert.equal(writebacks.length, 0);
    assert.equal(await fs.readFile(paper, "utf8"), original);
    await apply.click();
    const accepted = page.waitForResponse(r => r.url().endsWith("/apply") && r.request().method() === "POST");
    await dialog.locator('[data-value="write"]').click();
    assert.equal((await accepted).status(), 200);
    assert.equal(writebacks.length, 1);
    assert.deepEqual(writebacks[0].patch_ids, ["p1"]);
    assert.equal(await fs.readFile(paper, "utf8"), original.replace(/\\begin\{proof\}[\s\S]*?\\end\{proof\}/, after));
    await draft.locator(".draft-actions").getByText("已写回").waitFor();
    await page.locator('[data-view="reader"]').click();
    if (await page.locator("#engine option").filter({ hasText: "pdflatex" }).count()) {
      await page.locator("#engine").selectOption("pdflatex");
      const compilation = page.waitForResponse(r => r.url().endsWith("/builds") && r.request().method() === "POST", {
        timeout: 90000,
      });
      await page.locator("#compile").click();
      await dialog.locator('[data-value="build"]').click();
      const build = await (await compilation).json();
      assert.equal(build.status, "success", build.log);
      await page.locator("#pdf-pane iframe").waitFor();
    }
    await page.locator('[data-nav="history"]').click();
    const undone = page.waitForResponse(r => r.url().endsWith("/undo"));
    await page.locator('[data-action="undo-change"]').click();
    assert.equal((await undone).status(), 200);
    assert.equal(await fs.readFile(paper, "utf8"), original);
    await page.locator("#navlist").getByText("已撤销", { exact: true }).waitFor();

    await page.locator("#home").click();
    await page.locator("#multi-example").click();
    await page.locator('#navlist [data-id="lem:inner-order"]').click();
    assert.equal(await page.locator("#part").inputValue(), "proof");
    await page.locator("#scope-options summary").click();
    await page.locator("#instructions").fill("不要写回。");
    await page.locator("#start").click();
    await draft.locator(".polished").filter({ hasText: "The sequence is bounded." }).waitFor();
    assert.equal(starts.at(-1).edit_scope, "none");
    assert.equal(await apply.count(), 0);
    await page.locator('#navlist [data-id="rem:limits"]').click();
    await page.locator("#reader-pane").filter({ hasText: "Every bounded monotone real function" }).waitFor();
    await page.locator("#start").click();
    await draft.locator(".draft-state").filter({ hasText: "没有对应的离线改稿" }).waitFor();
    assert.equal(await draft.locator(".draft-column").count(), 0);
    // Explicitly selecting a file should never trigger an automatic submission.
    await page.locator("#main").selectOption({ label: "previous.tex" });
    await page.locator("#target-name").filter({ hasText: "当前文件 · previous.tex" }).waitFor();
    assert.ok(await page.locator("#compile").isDisabled());
    await page.locator("#main").selectOption({ label: "sections/limits.tex" });
    await page.locator("#target-name").filter({ hasText: "当前文件 · sections/limits.tex" }).waitFor();
    await page.locator("#scope-options summary").click();
    await page.locator("#whole").click();
    await page.locator("#target-name").filter({ hasText: "含引入文件" }).waitFor();
    await page.locator("#current-file").click();
    assert.match(await page.locator("#target-name").innerText(), /当前文件 · main\.tex/);
    assert.doesNotMatch(await page.locator("#edit-scope").textContent(), /sections\//);
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 844 });
      await page.locator("#current-file").waitFor();
      for (const id of ["main", "current-file", "start"]) {
        const box = await page.locator("#" + id).boundingBox();
        assert.ok(box && box.x >= 0 && box.x + box.width <= width, id + " should fit " + width);
      }
    }
    assert.equal(writebacks.length, 1);
    assert.equal(starts.length, 3);
    assert.deepEqual(errors, []);
    console.log("Passed Dini preview, highlighting, mobile layout, reload, apply, undo and isolated selections.");
  } finally {
    if (browser) await browser.close();
    if (server.exitCode === null && server.signalCode === null) {
      const stopped = new Promise(resolve => server.once("exit", resolve));
      server.kill("SIGTERM");
      await stopped;
    }
    await fs.rm(temp, { recursive: true, force: true });
  }
}
run().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
