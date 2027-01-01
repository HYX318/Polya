// Labels and formatting for editor controls, claims and tasks.

export const reviewMode = "polish";
export const providerNames = { demo: "离线演示", codex: "Codex CLI", openai: "OpenAI API" };
const statuses = {
  queued: "排队中",
  running: "执行中",
  revising: "修订中",
  waiting_author: "等待作者回复",
  completed: "已完成",
  partial: "部分完成",
  failed: "失败",
  cancelled: "已取消",
  ready: "待写回",
  decision: "需作者决定",
  blocked: "不可应用",
  edited: "改文待复核",
  accepted: "已接受",
  rejected: "已拒绝",
  searched: "已检索",
  unavailable: "不可用",
  disabled: "已关闭",
  pending: "待处理",
};

export const zh = s => statuses[s] || s;
export const pending = t => t && ["queued", "running", "revising", "waiting_author"].includes(t.status);
export const scopeUpgradeNote = "请重新启动 python3 polya.py，刷新页面后使用自动润色。";
export const basename = p =>
  String(p || "")
    .split("/")
    .filter(Boolean)
    .pop() || "/";

export function claimTitle(c) {
  const prefix = c.kind.charAt(0).toUpperCase() + c.kind.slice(1);
  const title = c.title || c.label;
  return prefix + (c.number ? " " + c.number : "") + (title && title !== c.kind + "（无标签）" ? " · " + title : "");
}

export function claimReading(c) {
  return { title: claimTitle(c), ranges: [...c.statement, ...c.proofs], claimId: c.id };
}
