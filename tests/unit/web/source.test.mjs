import test from "node:test";
import assert from "node:assert/strict";
import {
  byteOffset,
  displayOffset,
  cleanLines,
  updateRaw,
  fileTreeRows,
  revealFile,
  sameRanges,
  taskInScope,
  targetLocation,
} from "../../../web/static/shared/source.js";

test("a selected remark cannot display an unrelated whole-paper task", () => {
  const remark = { file_id: "main", start: 400, end: 580 },
    full = { file_id: "main", start: 0, end: 7000 };
  const old = { id: "whole-task", main_id: "main", revision: "rev", targets: [full] };
  assert.equal(taskInScope(old, "", "main", "rev", [remark]), false);
  assert.equal(taskInScope(old, "whole-task", "main", "rev", [remark]), true);
  assert.equal(taskInScope({ ...old, targets: [remark] }, "", "main", "rev", [remark]), true);
  assert.equal(taskInScope({ ...old, targets: [remark] }, "", "main", "next", [remark]), false);
  assert.equal(sameRanges([full, remark], [remark, remark]), false);
  assert.equal(sameRanges([full, remark], [remark, full]), true);
  assert.equal(targetLocation({ path: "main.tex", line: 18, text: "one\r\ntwo\r\n" }), "main.tex:18–19");
});
test("a change inside a chapter points to the lines of that passage", () => {
  const chapter = { path: "chapter.tex", line: 8, text: "甲\r\n乙\n第一行\r\n第二行\r\n甲\r\n" };
  assert.equal(targetLocation(chapter, "第一行\r\n第二行\r\n"), "chapter.tex:10–11");
  assert.equal(targetLocation(chapter, "乙"), "chapter.tex:9");
  assert.equal(targetLocation(chapter, "甲"), "chapter.tex:8–12");
});

test("UTF-8 half-open selections round trip through textarea UTF-16 positions", () => {
  const raw = "中😀e\u0301\r\n$α≤β$\n末\r";
  const display = cleanLines(raw);
  for (let i = 0; i <= display.length; i++) {
    if (i === 2) {
      assert.throws(() => byteOffset(raw, i));
      continue;
    }
    assert.equal(displayOffset(raw, byteOffset(raw, i)), i);
  }
  assert.equal(byteOffset(raw, display.indexOf("$")), 12);
});
test("untouched mixed line endings and combining characters remain exact", () => {
  const raw = "中😀e\u0301\r\nold\n后\r";
  assert.equal(updateRaw(raw, cleanLines(raw).replace("old", "new\nline")), "中😀e\u0301\r\nnew\r\nline\n后\r");
  assert.equal(updateRaw(raw, cleanLines(raw)), raw);
});

test("nested file navigation preserves independent expansion on same-named branches", () => {
  const tail = "二/三/四/五/六/七/八/main.tex";
  const files = [
    { id: "left", path: "左/" + tail },
    { id: "right", path: "右/" + tail },
    { id: "root", path: "main.tex" },
  ];
  const expanded = new Set();
  const visible = () => fileTreeRows(files, expanded);
  assert.equal(visible().length, 3);
  revealFile(files[0].path, expanded);
  assert.equal(expanded.size, 8);
  assert.equal(visible().find(row => row.depth === 8).file.id, "left");
  assert.ok(!visible().some(row => row.file?.id === "right"));
  revealFile(files[1].path, expanded);
  expanded.delete("左/二/三");
  assert.ok(!visible().some(row => row.file?.id === "left"));
  assert.ok(visible().some(row => row.file?.id === "right"));
  expanded.add("左/二/三");
  assert.equal(visible().filter(row => row.file?.path.endsWith("main.tex")).length, 3);
});

test("reader selection keeps original byte ranges across included files", async () => {
  const { paragraphSourceRanges } = await import("../../../web/static/shared/source.js");
  const left = "题🌱\r\nA",
    right = "e\u0301∑.";
  const fragments = [
    { file_id: "a", path: "a.tex", from: 0, to: left.length, start: 4, line: 2, revision: "a1", text: left },
    {
      file_id: "b",
      path: "b.tex",
      from: left.length,
      to: left.length + right.length,
      start: 8,
      line: 5,
      revision: "b1",
      text: right,
    },
  ];
  assert.deepEqual(paragraphSourceRanges(fragments, [{ start: left.indexOf("A"), end: left.length + 2 }]), [
    { file_id: "a", path: "a.tex", revision: "a1", line: 3, start: 13, end: 14 },
    { file_id: "b", path: "b.tex", revision: "b1", line: 5, start: 8, end: 11 },
  ]);
});
