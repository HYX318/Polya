import { test } from "node:test";
import assert from "node:assert/strict";
import {
  beginWorkspace,
  buffer,
  desk,
  dirty,
  expandedFolders,
  jobs,
  pdf,
  reader,
  scope,
  trackedSource,
} from "../../../web/static/editor/state.js";

test("switching papers clears source, authorized selections, tasks, PDF and reading locations", () => {
  const session = { token: "local" };
  desk.session = session;
  beginWorkspace({ id: "first", main_id: "main" });
  desk.files = [{ id: "main" }];
  desk.outline = { revision: "r1" };
  desk.prefs = { paper: "first" };
  buffer.file = trackedSource();
  buffer.raw = "local draft";
  buffer.external = { text: "on disk" };
  reader.mainPreamble = { id: "main", text: "preamble from first" };
  reader.locations.push("old");
  scope.activeRanges.push("old");
  scope.keptRanges.push("old");
  scope.selectedParagraphs.push("old");
  jobs.history.push("old");
  jobs.version = "1";
  jobs.task = { id: "old" };
  jobs.highlight = false;
  pdf.build = { pdf_url: "first.pdf" };
  expandedFolders.add("chapter");
  assert.ok(dirty());

  const tickets = () => [desk.epoch, buffer.request, reader.request, scope.version, jobs.request];
  const old = tickets();
  const epoch = beginWorkspace({ id: "second", main_id: "main" });
  assert.equal(desk.epoch, epoch);
  assert.ok(tickets().every((ticket, i) => ticket > old[i]));
  assert.equal(desk.session, session);
  assert.equal(jobs.highlight, false);
  assert.equal(dirty(), false);
  assert.equal(trackedSource(), undefined);
  assert.equal(buffer.raw, "");
  assert.equal(buffer.external, null);
  assert.equal(desk.outline, null);
  assert.deepEqual(desk.prefs, {});
  assert.equal(reader.mainPreamble, null);
  assert.equal(jobs.task, null);
  assert.equal(jobs.version, "");
  assert.deepEqual(pdf.build, {});
  assert.equal(expandedFolders.size, 0);
  for (const list of [scope.activeRanges, scope.keptRanges, scope.selectedParagraphs, reader.locations, jobs.history])
    assert.deepEqual(list, []);
});

test("switching main files keeps the same folder tree until the workspace closes", () => {
  beginWorkspace({ id: "project", main_id: "a" });
  expandedFolders.add("chapters");
  buffer.switching = true;
  beginWorkspace({ id: "project", main_id: "b" });
  assert.ok(expandedFolders.has("chapters"));
  assert.ok(buffer.switching);
  buffer.switching = false;
  beginWorkspace(null);
  assert.equal(desk.workspace, null);
  assert.equal(expandedFolders.size, 0);
});
