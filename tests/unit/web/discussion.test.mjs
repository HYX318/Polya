import assert from "node:assert/strict";
import test from "node:test";
import {
  issueDraftKey,
  readIssueDraft,
  saveIssueDraft,
  replyReceipt,
  discussionGroups,
  issueHeading,
  authorSuggestion,
} from "../../../web/static/editor/discussion.js";

test("drafts survive reopen and retries but never cross issue or task boundaries", () => {
  const values = new Map();
  const storage = {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
  const key = issueDraftKey("workspace", "task:one", "referee-1");
  saveIssueDraft(key, "定义在第 2 节。", storage);
  const saved = readIssueDraft(key, storage);
  assert.equal(saved.text, "定义在第 2 节。");
  assert.ok(saved.client_id);
  saveIssueDraft(key, saved.text, storage);
  assert.deepEqual(readIssueDraft(key, storage), saved);
  for (const other of [
    issueDraftKey("workspace", "task:one", "referee-2"),
    issueDraftKey("workspace:task", "one", "referee-1"),
  ]) {
    assert.equal(readIssueDraft(other, storage).text, "");
  }
  saveIssueDraft(key, "第 2 节的假设 H1。", storage);
  assert.notEqual(readIssueDraft(key, storage).client_id, saved.client_id);
  saveIssueDraft(key, "", storage);
  assert.equal(readIssueDraft(key, storage).text, "");
});

test("only unresolved questions enter the author queue, including unresolved historical P3 and P4", () => {
  const issue = (id, verdict, severity, target_id = "selected") => ({ id, verdict, severity, target_id });
  const issues = [
    issue("outside", "open", "P0", "other"),
    issue("with-draft", "resolved", "P1"),
    issue("with-reply", "resolved", "P2"),
    issue("finished", "resolved", "P1"),
    issue("minor", "open", "P4"),
    issue("unclear", "open", "P3"),
    issue("urgent", "open", "P0"),
    { ...issue("comparison", "noted", "P3"), kind: "note" },
    { ...issue("wording", "noted", "P4"), kind: "optional" },
  ];
  const rows = discussionGroups(
    issues,
    [{ id: "selected" }],
    [{ issue_id: "with-reply" }, { issue_id: "outside" }],
    id => id === "with-draft"
  );
  assert.deepEqual(
    rows.question.map(i => i.id),
    ["urgent", "unclear", "minor"]
  );
  assert.deepEqual(
    rows.resolved.map(i => i.id),
    ["with-draft", "with-reply", "finished"]
  );
  assert.deepEqual(
    rows.note.map(i => i.id),
    ["comparison"]
  );
  assert.deepEqual(
    rows.optional.map(i => i.id),
    ["wording"]
  );
});

test("cards foreground a concrete question or verdict, keeping the derivation in details", () => {
  const reason = "由协作性和 Lipschitz 界推出保序，再迭代得到估计。".repeat(12);
  const resolved = { reason, category: "比较段", verdict: "resolved", resolution: "两种估计均成立，无需修改。" };
  assert.equal(issueHeading(resolved), resolved.resolution);
  const question = { ...resolved, verdict: "open", suggestion: "请指出该上界对时间平移一致的依据。" };
  assert.equal(issueHeading(question), question.suggestion);
  assert.equal(issueHeading({ ...question, headline: "哪个估计控制所有时间平移？" }), "哪个估计控制所有时间平移？");
  assert.equal(issueHeading({ ...question, headline: "端点还需什么条件？" + reason }), "端点还需什么条件？");
  assert.equal(issueHeading({ ...question, headline: "A".repeat(500) }), question.suggestion);
  assert.equal(issueHeading({ ...question, suggestion: "保留原文。" }), "比较段");
  assert.equal(authorSuggestion({ ...question, suggestion: "无需修改。" }), "");
  assert.equal(authorSuggestion({ ...question, verdict: "resolved" }), "");
});

test("saved replies only claim verification when the verifier actually used them", () => {
  assert.equal(replyReceipt({}, true), "已保存，尚无复核记录");
  assert.equal(replyReceipt({ included_by: [] }, false), "已保存，待另行复核");
  assert.equal(replyReceipt({ included_by: ["editor"] }, true), "已纳入综合审校，尚无复核记录");
  assert.equal(replyReceipt({ included_by: ["editor"] }, false), "已纳入综合审校，待另行复核");
  assert.equal(replyReceipt({ included_by: ["editor", "verifier"] }, false), "已纳入复核");
});
