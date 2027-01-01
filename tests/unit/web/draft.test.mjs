import assert from "node:assert/strict";
import test from "node:test";
import { composeDraft, toggleSuggestion, isSelectable } from "../../../web/static/editor/draft.js";

const targets = [
  { id: "a", text: "前😀 abc abcde。\r\nDone." },
  { id: "b", text: "Done.\nEnd." },
];
const patch = (id, target_id, before, after, status = "ready", group = null) => ({
  id,
  target_id,
  before,
  after,
  status,
  group,
});
function preview(patches, ids, changes = [], journal = []) {
  return composeDraft({ targets, patches, changes }, new Set(ids), journal);
}

test("chosen edits compose in their own complete frozen passages and permit deletion", () => {
  const a = patch("1", "a", "abcde", "Done."),
    b = patch("2", "a", "Done.", "Finished.");
  const c = patch("3", "b", "Done.\n", "");
  const result = preview([b, a, c], ["1", "2", "3"]);
  assert.deepEqual(result.errors, []);
  assert.deepEqual(
    result.passages.map(s => s.candidate),
    ["前😀 abc Done.。\r\nFinished.", "End."]
  );
  assert.deepEqual(
    preview([b, a, c], []).passages.map(s => s.candidate),
    targets.map(t => t.text)
  );
});

test("accepted edits are present until their change is undone", () => {
  const accepted = patch("1", "a", "abcde", "short", "accepted"),
    next = patch("2", "a", "前😀", "先");
  const log = [{ id: "ch1", patch_ids: ["1"] }];
  assert.equal(preview([accepted, next], ["2"], log).passages[0].candidate, "先 abc short。\r\nDone.");
  const undone = [{ undo_of: "ch1", status: "committed" }];
  assert.equal(preview([accepted, next], ["2"], log, undone).passages[0].candidate, "先 abc abcde。\r\nDone.");
});

test("ambiguous, overlapping and stale candidates cannot be composed", () => {
  assert.ok(preview([patch("1", "a", "abc", "x")], ["1"]).errors.length);
  assert.ok(preview([patch("1", "b", "Done.", ""), patch("2", "b", "one", "word")], ["1", "2"]).errors.length);
  assert.ok(preview([patch("1", "b", "Done.", "", "rejected")], ["1"]).errors.length);
  assert.ok(preview([patch("1", "a", "End.", "New")], ["1"]).errors.length);
  assert.ok(preview([patch("1", "c", "End.", "New")], ["1"]).errors.length);
});

test("logical groups toggle together and strength decisions stay separate", () => {
  const p = [
    patch("1", "a", "前😀", "", "ready", "g"),
    patch("2", "b", "Done.", "", "ready", "g"),
    patch("3", "b", "End.", "Stop.", "decision"),
  ];
  let ids = toggleSuggestion(p, new Set(), "1", true);
  assert.deepEqual([...ids], ["1", "2"]);
  ids = toggleSuggestion(p, ids, "3", true);
  assert.deepEqual([...ids], ["3"]);
  assert.deepEqual([...toggleSuggestion(p, ids, "2", true)], ["1", "2"]);
  p[1].status = "blocked";
  assert.equal(isSelectable(p[0], p), false);
});
