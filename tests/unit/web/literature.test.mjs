import assert from "node:assert/strict";
import test from "node:test";
import { literatureEvidence } from "../../../web/static/editor/literature.js";

const base = {
  mode: "joint",
  provider: "codex",
  status: "completed",
  web_search: true,
  search: { status: "searched", queries: [] },
  records: {},
  errors: {},
  sources: [],
  events: [],
};

test("requested theorem locators, actual queries, raw sources and unresolved citations remain distinct", () => {
  const report = {
    ...base,
    status: "partial",
    search: {
      status: "partial",
      queries: ["Example paper PDF"],
      summary: "只读到了摘要。",
      citations: [
        {
          title: "Example paper",
          authors: "A. Author",
          year: "2001",
          doi: "10.1234/example",
          locators: ["Theorem 6.3"],
        },
      ],
      sources: [
        { title: "Publisher abstract", access: "abstract", url: "https://example.org/article", locator: "Abstract" },
      ],
      unverified: ["Example paper · Theorem 6.3"],
    },
    errors: { literature: "输出格式不符合约定。" },
  };
  const html = literatureEvidence(report);
  const [online, assessment] = html.split('<section data-evidence="literature">');
  assert.match(online, /公开检索 · 部分完成/);
  assert.match(online, /提交检索的引文[\s\S]*10\.1234\/example · Theorem 6\.3/);
  assert.match(online, /实际查询<\/h4><ul><li>Example paper PDF<\/li>/);
  assert.match(online, /只读到了摘要/);
  assert.match(online, /检索来源[\s\S]*Publisher abstract[\s\S]*仅摘要/);
  assert.match(online, /href="https:\/\/example\.org\/article"/);
  assert.match(online, /尚未核实的引文或定位[\s\S]*Example paper · Theorem 6\.3/);
  assert.doesNotMatch(online, /输出格式不符合约定|已取得全文/);
  assert.match(assessment, /文献适用性 · 未完成[\s\S]*输出格式不符合约定/);
});

test("submitted metadata alone does not look like a search or a verified original", () => {
  const html = literatureEvidence({
    ...base,
    mode: "reasoning",
    search: {
      status: "unavailable",
      queries: [],
      citations: [{ arxiv: "2301.01234", locators: ["Section 4"] }],
      reason: "当前 CLI 未提供公开检索工具。",
    },
  });
  assert.match(html, /公开检索 · 不可用/);
  assert.match(html, /提交检索的引文[\s\S]*arXiv 2301\.01234 · Section 4/);
  assert.match(html, /没有记录实际查询词/);
  assert.match(html, /当前 CLI 未提供公开检索工具/);
  assert.doesNotMatch(html, /实际查询<\/h4>|检索来源|已取得全文|文献适用性/);
});

test("an older role record and a reused search keep their provenance and escape untrusted data", () => {
  const old = {
    ...base,
    search: { status: "searched", queries: ["<script>q</script>"] },
    records: {
      search: [{ sources: [{ title: "<img src=x>", url: "javascript:bad()", access: "unavailable" }] }],
      literature: [{ summary: "未能对应原命题。" }],
    },
    events: [{ role: "search", phase: "reused" }],
    sources: [{ title: "论文附录", url: "appendix.tex", locator: "Lemma 2", relation: "adapt", access: "full_text" }],
  };
  const html = literatureEvidence(old);
  assert.match(html, /复用了同一选区当日的检索记录/);
  assert.match(html, /本次记录未列出具体引文/);
  assert.match(html, /&lt;script&gt;q/);
  assert.match(html, /&lt;img src=x&gt;/);
  assert.doesNotMatch(html, /<script>|<img src=x>|href="javascript:/);
  assert.match(html, /文献适用性 · 已完成[\s\S]*未能对应原命题[\s\S]*可调整后引用/);

  const empty = literatureEvidence({ ...old, search: { ...old.search, sources: [] } });
  assert.doesNotMatch(empty, /&lt;img src=x&gt;/);
});
