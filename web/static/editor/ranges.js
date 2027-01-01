// Compute authorized edit ranges and match saved tasks to the current selection.
import { sameRanges, taskInScope } from "../shared/source.js";
import { area } from "./dom.js";
import { buffer, desk, jobs, scope } from "./state.js";

export function groupedRanges() {
  const all = [...scope.keptRanges, ...scope.activeRanges];
  return [...new Map(all.map(r => [r.id || [r.file_id, r.start, r.end, r.revision].join("/"), r])).values()];
}

export function visibleTask() {
  return !scope.selecting &&
    taskInScope(jobs.task, jobs.openedTaskId, desk.workspace?.main_id, scope.revision, chosenRanges())
    ? jobs.task
    : null;
}

export function changeSelection(resetWhole = true) {
  ++scope.version;
  ++jobs.request;
  ++buffer.request;
  scope.selecting = false;
  if (resetWhole) scope.wholeSelected = false;
  jobs.openedTaskId = "";
  if (desk.workspace?.main_id)
    sessionStorage.removeItem("polya:task:" + desk.workspace.id + ":" + desk.workspace.main_id);
}

export function includesWholePaper(ranges) {
  return (
    scope.wholeSelected &&
    desk.outline &&
    sameRanges(
      ranges,
      desk.outline.whole.filter(r => r.end > r.start)
    )
  );
}

export function readonlyMode() {
  return /(?:只(?:读|审阅|审查|提建议)|不(?:要)?(?:写回|改稿|改正文))/.test(area("instructions").value);
}

export function instructionParts() {
  const m = area("instructions").value.match(
    /(?:只|仅)(?:修改|改|审查|审)第?\s*([0-9]+(?:\s*[、,，和及]\s*[0-9]+)*)\s*(?:条|段|项|处)/
  );
  return m ? m[1].split(/\s*[、,，和及]\s*/).map(Number) : [];
}

export function chosenRanges() {
  const ins = area("instructions").value;
  let rr = groupedRanges();
  const which = instructionParts();
  if (which.length) {
    if (which.some(n => n < 1 || n > rr.length)) return [];
    rr = rr.filter((_, i) => which.includes(i + 1));
  }
  if (/(?:不要动|不要改|不动|保留)(?:定理|引理)?陈述/.test(ins)) {
    const protectedRanges = (desk.outline?.claims || []).flatMap(c => c.statement);
    rr = rr.filter(r => !protectedRanges.some(s => r.file_id === s.file_id && r.start < s.end && s.start < r.end));
  }
  return rr;
}
