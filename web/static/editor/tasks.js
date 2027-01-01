// Submit reviews, track results and apply or undo approved patches.
import { composeDraft, isSelectable } from "./draft.js";
import { escaped as h } from "../shared/source.js";
import { compilePDF, refreshBuild } from "./build.js";
import { api, scoped } from "./client.js";
import { area, button, el, input, message, modal, select } from "./dom.js";
import { openFile, refreshOutline, syncSource } from "./files.js";
import { pending, reviewMode, scopeUpgradeNote } from "./labels.js";
import { refreshHistory, renderNav } from "./navigation.js";
import { comparedPatches, diff, renderDiff, renderDraft, setView } from "./preview.js";
import { chosenRanges, includesWholePaper, readonlyMode, visibleTask } from "./ranges.js";
import { renderScope } from "./scope.js";
import { buffer, desk, dirty, jobs, needsReviewServer, scope, trackedSource } from "./state.js";

export async function startTask() {
  if (jobs.submitting || scope.selecting || buffer.switching || pending(visibleTask())) return;
  if (dirty() || buffer.external) throw new Error("请先保存或合并当前编辑，再润色。");
  const ranges = chosenRanges();
  if (!desk.workspace?.main_id || !desk.outline || !ranges.length) throw new Error("请选择 TeX 文件及润色范围。");
  if (desk.outline.revision !== scope.revision) throw new Error("目标版本已改变，请重新选择。");
  const provider = select("provider").value;
  const epoch = desk.epoch,
    version = scope.version,
    reviewScope = includesWholePaper(ranges) ? "whole" : "selected";
  if (needsReviewServer()) throw new Error(scopeUpgradeNote);
  // The provider and scope are displayed beside the explicit action.
  const consent = provider !== "demo";
  el("scope-options").removeAttribute("open");
  jobs.submitting = true;
  renderScope();
  try {
    const t = await api(scoped("tasks"), "POST", {
      main_id: desk.workspace.main_id,
      revision: desk.outline.revision,
      mode: reviewMode,
      provider,
      consent,
      review_scope: reviewScope,
      web_search: false,
      edit_scope: readonlyMode() ? "none" : "selected_ranges",
      instructions: area("instructions").value,
      targets: ranges.map(r =>
        r.id ? { range_id: r.id } : { file_id: r.file_id, start: r.start, end: r.end, revision: r.revision }
      ),
    });
    if (epoch !== desk.epoch) return;
    if (version === scope.version) {
      jobs.openedTaskId = t.id;
      assignTask(t);
      scope.keptRanges = [];
    }
    await refreshHistory(epoch);
  } finally {
    if (epoch === desk.epoch) {
      jobs.submitting = false;
      renderScope();
    }
  }
}

export function assignTask(t, fromHistory = false) {
  const switched = jobs.task?.id !== t.id;
  if (!switched && t.version < jobs.task.version) return;
  jobs.task = t;
  if (fromHistory) jobs.openedTaskId = t.id;
  jobs.version =
    t.version +
    ":" +
    t.status +
    ":" +
    t.events?.length +
    ":" +
    String(t.stale) +
    ":" +
    t.patches?.map(p => p.status).join();
  const shown = visibleTask();
  if (shown) sessionStorage.setItem("polya:task:" + desk.workspace.id + ":" + t.main_id, t.id);
  button("comparison-tab").disabled = !shown;
  renderNav();
  if (shown && (switched || fromHistory)) {
    input("mobile-reader").checked = true;
    setView("draft");
    el("draft-pane").scrollTop = 0;
  } else if (desk.view === "draft") renderDraft();
  else if (desk.view === "diff") renderDiff();
}

export async function loadTask(id, fromHistory = false) {
  const epoch = desk.epoch,
    request = ++jobs.request,
    previousId = jobs.task?.id;
  const t = await api(scoped("tasks/" + id));
  if (epoch === desk.epoch && request === jobs.request && jobs.task?.id === previousId) assignTask(t, fromHistory);
}

export async function copyPolished() {
  const t = visibleTask();
  if (!t || t.status !== "completed") return;
  const text = comparedPatches(t)
    .map(p => p.after)
    .join("\n\n");
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    message("已复制润色后的 TeX。");
  } catch {
    await modal("润色后的 TeX", '<textarea readonly rows="12" id="copy-source">' + h(text) + "</textarea>");
  }
}

export async function applyIds(ids) {
  if (dirty() || buffer.external) throw new Error("请先保存或合并当前编辑，再写回润色稿。");
  if (!ids.length) throw new Error("当前没有可写回的改动。");
  if (
    jobs.writingDraft ||
    !visibleTask() ||
    jobs.task.edit_scope === "none" ||
    jobs.task.stale ||
    jobs.task.main_id !== desk.workspace.main_id ||
    jobs.task.status !== "completed"
  ) {
    throw new Error("请打开当前稿件已完成的对照，再写回润色稿。");
  }
  const beforeTask = jobs.task,
    epoch = desk.epoch;
  const choices = beforeTask.patches.filter(p => ids.includes(p.id));
  if (choices.length !== ids.length || choices.some(p => p.status !== "ready" || !isSelectable(p, beforeTask.patches)))
    throw new Error("润色稿已更新，请重新预览。");
  const { errors } = composeDraft(beforeTask, new Set(ids), jobs.changes);
  if (errors.length) throw new Error(errors.join(" "));
  const destinations = [
    ...new Set(beforeTask.targets.filter(r => choices.some(p => p.target_id === r.id)).map(r => r.path)),
  ];
  const approved = await modal(
    "写回润色稿？",
    `<p>确认后将更新 ${destinations.map(path => "<b>" + h(path) + "</b>").join("、")} 中的 ${ids.length} 项修改。</p>`,
    [
      ["继续比较", "cancel"],
      ["确认写回", "write"],
    ]
  );
  if (approved !== "write" || desk.epoch !== epoch || visibleTask()?.id !== beforeTask.id || jobs.writingDraft) return;
  jobs.writingDraft = true;
  renderDraft();
  try {
    const applied = await api(scoped("tasks/" + beforeTask.id + "/apply"), "POST", {
      patch_ids: ids,
      version: beforeTask.version,
      revision: beforeTask.revision,
    });
    if (epoch === desk.epoch && jobs.task?.id === beforeTask.id) assignTask(applied.task);
  } catch (e) {
    if (e.status === 409) {
      if (epoch !== desk.epoch) return;
      const selected = beforeTask.patches.filter(p => ids.includes(p.id));
      const targets = beforeTask.targets.filter(t => selected.some(p => p.target_id === t.id));
      const entries = await Promise.all(
        [...new Set(targets.map(t => t.file_id))].map(async id => {
          const source = await api(scoped("files/" + id));
          return `<details><summary>当前磁盘版本 · ${h(source.path)}</summary><textarea rows="6" readonly>${h(source.text)}</textarea></details>`;
        })
      );
      if (epoch !== desk.epoch) return;
      const choice = await modal(
        "写回冲突",
        `<p>${h(e.message)}</p><details><summary>查看 TeX 差异</summary>${selected.map(diff).join("")}</details>${entries.join("")}
        <p>原文件和润色稿都已保留，可重新选择原文。</p>`,
        [
          ["保留对照", "keep"],
          ["重新选择原文", "read"],
        ]
      );
      if (epoch === desk.epoch && choice === "read") {
        if (targets[0]) await openFile(targets[0].file_id);
        if (epoch !== desk.epoch) return;
        await syncSource();
        if (epoch === desk.epoch) await refreshOutline(epoch);
      }
      return;
    }
    throw e;
  } finally {
    if (desk.epoch === epoch) {
      jobs.writingDraft = false;
      if (desk.view === "draft") renderDraft();
    }
  }
  if (epoch !== desk.epoch || jobs.task?.id !== beforeTask.id) return;
  await refreshAfterChange(epoch, beforeTask.id);
  if (epoch !== desk.epoch || jobs.task?.id !== beforeTask.id) return;
  message("已写回润色稿，可在历史中撤销。");
  if (desk.prefs.auto_compile && trackedSource()?.main_candidate) await compilePDF();
}

export async function undoChange(id) {
  if (dirty() || buffer.external) throw new Error("请先保存或合并当前编辑，再撤销写回。");
  const epoch = desk.epoch;
  await api(scoped("changes/" + id + "/undo"), "POST", {});
  await refreshAfterChange(epoch);
  if (desk.epoch === epoch) message("已撤销此修改。");
}

async function refreshAfterChange(epoch, taskId = undefined) {
  if (epoch !== desk.epoch) return;
  await syncSource();
  if (epoch !== desk.epoch) return;
  await refreshOutline(epoch);
  if (epoch !== desk.epoch) return;
  await refreshHistory(epoch);
  if (epoch !== desk.epoch) return;
  if (jobs.task && (!taskId || jobs.task.id === taskId)) await loadTask(jobs.task.id);
  if (epoch === desk.epoch) await refreshBuild(epoch);
}
