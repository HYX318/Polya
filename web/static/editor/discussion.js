// A reply belongs to one frozen issue in one workspace and task.
export function issueDraftKey(workspaceId, taskId, issueId) {
  return "polya:reply:" + [workspaceId, taskId, issueId].map(encodeURIComponent).join(":");
}

export function readIssueDraft(key, storage = sessionStorage) {
  try {
    const draft = JSON.parse(storage.getItem(key));
    if (typeof draft?.text === "string" && typeof draft.client_id === "string") return draft;
  } catch {}
  return { text: "", client_id: "" };
}

export function saveIssueDraft(key, text, storage = sessionStorage) {
  if (!text) {
    storage.removeItem(key);
    return;
  }
  const previous = readIssueDraft(key, storage);
  if (text !== previous.text) {
    storage.setItem(key, JSON.stringify({ text, client_id: crypto.randomUUID() }));
  }
}

export function replyReceipt(reply, active) {
  const roles = reply.included_by || [];
  if (roles.includes("verifier")) return "已纳入复核";
  if (roles.includes("editor")) return active ? "已纳入综合审校，尚无复核记录" : "已纳入综合审校，待另行复核";
  return active ? "已保存，尚无复核记录" : "已保存，待另行复核";
}

export function issueKind(issue) {
  if (issue.verdict === "resolved") return "resolved";
  if (issue.kind === "note" || issue.kind === "optional") return issue.kind;
  return "question";
}

export function issueHeading(issue) {
  const supplied = issue.headline?.trim();
  if (supplied && supplied.length <= 130) return supplied;
  const sentence = supplied?.match(/^[^。！？!?\n]{2,120}[。！？!?]/);
  if (sentence) return sentence[0];
  // Preserve historical wording. A long derivation is available in its own disclosure.
  const kind = issueKind(issue);
  const original = kind === "resolved" ? issue.resolution : issue.reason;
  if (original && original.length <= 100) return original;
  if (kind === "resolved" && issue.suggestion && issue.suggestion.length <= 100) return issue.suggestion;
  const action = authorSuggestion(issue);
  if (action && action.length <= 130) return action;
  return issue.category;
}

export function authorSuggestion(issue) {
  if (issueKind(issue) !== "question") return "";
  const advice = issue.suggestion?.trim();
  if (
    !advice ||
    /^(?:保留原文|无需修改|无须修改|无需改动|无需处理|保持原文|retain as written|no changes? needed)[。.!！]?$/i.test(
      advice
    )
  )
    return "";
  return advice;
}

export function discussionGroups(issues, targets, replies, hasDraft) {
  const targetIds = new Set(targets.map(target => target.id));
  const repliedIds = new Set(replies.map(reply => reply.issue_id));
  const groups = { question: [], resolved: [], note: [], optional: [] };
  for (const issue of issues) {
    if (targetIds.has(issue.target_id)) groups[issueKind(issue)].push(issue);
  }
  groups.question.sort((a, b) => a.severity.localeCompare(b.severity));
  const ongoing = issue => Number(repliedIds.has(issue.id) || hasDraft(issue.id));
  for (const rows of [groups.resolved, groups.note, groups.optional])
    rows.sort((a, b) => ongoing(b) - ongoing(a) || a.severity.localeCompare(b.severity));
  return groups;
}
