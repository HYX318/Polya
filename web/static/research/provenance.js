// Keep mathematical approval and the provenance of the argument visible separately.
import { action, badge, callout, details, head, line, raw, textBox } from "./ui.js";

const names = {
  elementary: "初等推导",
  unmatched: "所查范围内未见对应",
  known: "已有相同或更强结论",
  extension: "实质推广",
  adapted: "借鉴方法",
  uncertain: "待核实",
  same: "相同结论",
  stronger: "已有更强结果",
  application: "使用已有结果",
  method: "借鉴证明思路",
  definition: "沿用定义",
  credit: "须署引",
  distinct: "无需署引",
  missing: "说明缺失",
  misleading: "归属不准确",
  accurate: "署引已核对",
  pending: "等待查找",
  checking: "等待核实原文",
  verified: "已核实原文",
  unavailable: "缺少原文或授权",
  unverified: "原文未核实",
};
function term(code) {
  return Object.hasOwn(names, code) ? names[code] : "未核实";
}

function scopeDetails(scope) {
  const routes = scope.public.map(x => x.provider + " · " + x.query + "（" + x.count + " 条）").join("\n");
  return details(
    "查看检索范围和命中位置",
    line("授权参考资料", scope.references + " 份，其中可读原文 " + scope.originals + " 份") +
      textBox("结论检索词", scope.terms.result.join("、")) +
      textBox("方法检索词", scope.terms.method.join("、")) +
      textBox("公开检索", routes || "本轮没有已完成的公开检索。") +
      scope.entries
        .map(item => {
          const pages = [...new Set([...item.background, ...item.matches.map(x => x.page)])];
          const header = item.header?.length ? " · 首页书目信息 " + item.header.join("、") : "";
          return line(item.id, (pages.join("、") || (item.available ? "未命中片段" : "仅有书目")) + header);
        })
        .join("")
  );
}

function priorRecord(s, row, current) {
  const a = row.audit;
  const lookup = s.prior_lookups?.find(r => r.call === row.call);
  const continuation = lookup?.followup_of;
  const pages = Object.keys(lookup?.windows || {}).sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
  const label = row.blocked
    ? "未通过"
    : continuation
      ? "本机跨页续读"
      : a.decision === "lookup"
        ? "已请求补查"
        : a.decision === "need_source"
          ? "待补原文"
          : current
            ? "已核查"
            : "历史记录";
  const status = row.blocked ? "gap" : current ? "verified" : "unverified";
  return details(
    row.claim + " · " + label + " · " + term(a.result) + " / " + term(a.method),
    badge(status, label) +
      action("call", "调用 #" + row.call, "", "bare", row.call) +
      line("检查点", "R" + row.revision) +
      (row.blocked ? callout(row.blocked, "warning") : "") +
      textBox("已有结果", a.result_basis) +
      textBox("证明思路", a.method_basis) +
      a.comparisons.map(x => textBox(x.id + " · " + term(x.assessment), x.reason)).join("") +
      a.credits
        .map(credit => {
          const item = s.evidence?.[credit.id];
          const evidence =
            current && item?.status === "verified"
              ? action(
                  "evidence",
                  item.source + " · " + item.page + " · " + item.locator,
                  "sources",
                  "small-button",
                  credit.id
                )
              : "";
          return (
            '<div class="finding">' +
            line(term(credit.kind), credit.id) +
            textBox("借用位置", credit.step) +
            textBox("沿用内容与差异", credit.distinction) +
            evidence +
            "</div>"
          );
        })
        .join("") +
      textBox(continuation ? "上次查找说明" : a.decision === "lookup" ? "补查依据" : "判定说明", a.reason) +
      (a.query ? line("定位", a.source + " · " + a.query) : "") +
      (continuation ? line("续读来源", lookup.source + " · 接补查 #" + continuation) : "") +
      (lookup?.reused_from ? line("复用跨页记录", "补查 #" + lookup.reused_from) : "") +
      (pages.length ? line("研读范围", pages.join("、")) : "") +
      (lookup
        ? line(
            "补查结果",
            [lookup.status === "missing" ? "未定位到原文" : term(lookup.status), ...lookup.ids].join(" · ")
          )
        : "") +
      scopeDetails(row.scope) +
      raw(row, "查看原始溯源记录"),
    !!row.blocked || a.decision === "need_source"
  );
}

export function priorPanel(s, conflict = false) {
  const claims = Object.values(s.claims || {});
  const history = [...(s.prior_reviews || [])].reverse();
  const current = history.filter(
    row =>
      !conflict && !row.blocked && row.audit.decision === "clear" && s.claims?.[row.claim]?.prior?.call === row.call
  );
  const done = new Set(current.map(row => row.claim));
  const past = history.filter(row => !current.includes(row));
  const latest = past[0];
  const showLatest =
    latest && latest === history[0] && !done.has(latest.claim) && s.claims?.[latest.claim] && !conflict;
  const archived = showLatest ? past.slice(1) : past;
  const count = current.length + " / " + claims.length;
  const hint = "逐条核对已有结果、证明思路和定义来源。检索范围有限，未找到相同结论不能证明首创。";
  const missing = claims.filter(c => !done.has(c.id)).map(c => c.id);
  return (
    '<section class="card">' +
    head("文献溯源 · " + count, hint) +
    (conflict
      ? callout("当前检查点不能核实，以下溯源记录仅供历史对照。", "warning")
      : missing.length
        ? callout("尚未完成溯源的命题有 " + missing.join("、") + "。数学审稿不能替代文献核查。", "warning")
        : "") +
    (showLatest ? priorRecord(s, latest, false) : "") +
    current.map(row => priorRecord(s, row, true)).join("") +
    (archived.length
      ? details("补查与历史记录 · " + archived.length, archived.map(row => priorRecord(s, row, false)).join(""))
      : "") +
    "</section>"
  );
}

export function attributionDetails(rows) {
  if (!rows?.length) return "";
  return details(
    "逐处署引核对 · " + rows.length,
    rows
      .map(
        row =>
          '<div class="finding">' +
          line(row.claim + " · " + row.id, term(row.kind)) +
          textBox(term(row.assessment), row.reason) +
          textBox("稿件原句", row.passage) +
          "</div>"
      )
      .join(""),
    rows.some(row => row.assessment !== "accurate")
  );
}
