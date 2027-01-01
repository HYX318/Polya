// Compose a preview exclusively from the frozen task packet. Never locate a
// suggestion by searching another file or by searching a previous replacement.
export function revertedPatches(task, journal) {
  const undone = new Set(journal.filter(c => c.undo_of && c.status === "committed").map(c => c.undo_of));
  return new Set(task.changes.filter(c => undone.has(c.id)).flatMap(c => c.patch_ids));
}

export function isSelectable(patch, patches) {
  if (patch.status !== "ready" && patch.status !== "decision") return false;
  if (!patch.group) return true;
  const members = patches.filter(p => p.group === patch.group);
  return members.length === 1 || members.every(p => p.status === "ready");
}

export function toggleSuggestion(patches, ids, changed, on) {
  const selected = new Set(ids);
  const patch = patches.find(p => p.id === changed);
  if (!patch || !isSelectable(patch, patches)) return selected;
  const members = patch.group ? patches.filter(p => p.group === patch.group) : [patch];
  if (on && patch.status === "decision") selected.clear();
  if (on && patch.status !== "decision") for (const p of patches) if (p.status === "decision") selected.delete(p.id);
  for (const p of members) {
    if (on) selected.add(p.id);
    else selected.delete(p.id);
  }
  return selected;
}

/** @param {import('../../contracts').ReviewTask} task
 * @param {Set<string>} ids
 * @param {import('../../contracts').JournalEntry[]} journal */
export function composeDraft(task, ids, journal = []) {
  const undone = revertedPatches(task, journal);
  const active = task.patches.filter(p => (p.status === "accepted" && !undone.has(p.id)) || ids.has(p.id));
  const errors = [];
  const byTarget = new Map(task.targets.map(target => [target.id, []]));
  for (const p of active) {
    if (!byTarget.has(p.target_id) || (ids.has(p.id) && !isSelectable(p, task.patches))) {
      errors.push("建议的范围或复核状态已变化，请重新选择。");
      continue;
    }
    byTarget.get(p.target_id).push(p);
  }
  const passages = task.targets.map(target => {
    const edits = [];
    for (const patch of byTarget.get(target.id)) {
      const pos = target.text.indexOf(patch.before);
      if (!patch.before || pos < 0 || target.text.indexOf(patch.before, pos + 1) !== -1) {
        errors.push("一项建议无法在冻结原文中唯一定位。请取消勾选或重新审查。");
        return { target, candidate: null, count: 0 };
      }
      edits.push({ pos, end: pos + patch.before.length, patch });
    }
    let end = 0,
      candidate = "";
    for (const edit of edits.sort((a, b) => a.pos - b.pos)) {
      if (edit.pos < end) {
        errors.push("所选建议覆盖了同一处文字。请只保留其中一项。");
        return { target, candidate: null, count: 0 };
      }
      candidate += target.text.slice(end, edit.pos) + edit.patch.after;
      end = edit.end;
    }
    return { target, candidate: candidate + target.text.slice(end), count: edits.length };
  });
  return { passages, errors: [...new Set(errors)] };
}
