// Read history, inspect evidence and export reports.
import { renderManuscript } from "../shared/reader.js";
import { api, current, post, read } from "./client.js";
import { el, panel, show } from "./dom.js";
import { claimView, evidencePagesPath, excerptView, paperLinks } from "./records.js";
import { groups, quoteOrigin } from "./setup.js";
import { page } from "./state.js";
import { action, callout, dialog, esc as e, fileUrl, label, line, providerName, raw, sourceName } from "./ui.js";
import { costBreakdown } from "./views.js";

const quoted = value => "'" + value.replaceAll("'", "'\\''") + "'";

function workspaceInfo() {
  const commands = ["status", "doctor", page.model.start, "pause", "report"]
    .filter(Boolean)
    .map(
      cmd =>
        "./polya research " +
        cmd +
        " --workspace " +
        quoted(page.model.path) +
        (["run", "resume"].includes(cmd) ? " --background" : "")
    )
    .join("\n");
  show(
    dialog(
      "本机目录与终端命令",
      `${line("工作目录", page.model.path, true)}${action("copy-path", "复制目录", "copy", "small-button")}
    <p>也可以在 Pólya 项目根目录使用 CLI。请按需选取单条命令。</p>
    ${callout("run 和 resume 会启动正式研究，可能消耗 " + providerName(page.model.config) + " 额度。", "warning")}
    <pre>${e(commands)}</pre>${line("课题引擎", page.model.state.engine, true)}`
    )
  );
}

export const recordActions = {
  path() {
    workspaceInfo();
  },

  async "copy-path"(_id, button) {
    await navigator.clipboard.writeText(page.model.path);
    button.textContent = "已复制";
  },

  "compare-brief"() {
    show(
      dialog("磁盘与检查点对照", raw(page.model.state.brief, "检查点中的课题") + raw(page.model.brief, "当前磁盘输入")),
      true
    );
  },

  async pages(id) {
    const { pages } = await read("pages/" + page.model.status.revision + "/" + encodeURIComponent(id));
    show(
      dialog(
        sourceName(page.model.state.sources[id]),
        Object.entries(pages)
          .map(([k, page]) => `<h3>${e(k)}</h3><pre>${e(page)}</pre>`)
          .join("")
      ),
      true
    );
  },

  async evidence(id) {
    const checkpoint = page.model;
    const { pages, diagnostic } = await read(evidencePagesPath(checkpoint, id));
    if (page.model !== checkpoint) return;
    show(dialog("原文定位 · " + id, excerptView(checkpoint, id, pages, diagnostic)), true);
    panel.querySelector("mark")?.scrollIntoView({ block: "center" });
  },

  input(id) {
    const k = Object.keys(groups).find(k => Object.hasOwn(page.model.state.brief[k], id));
    if (k) show(dialog(groups[k] + " · " + id, `<pre>${e(page.model.state.brief[k][id])}</pre>`));
  },

  claim(id) {
    show(dialog("命题 · " + id, claimView(page.model, page.model.state.claims[id])), true);
  },

  async report() {
    const { text } = await read("report");
    show(
      dialog(
        "阶段报告",
        `<div class="buttons">${action("export", "保存到课题目录", "report")}
        <a class="btn" href="${current()}/report.zip" download>下载完整记录</a></div>
        <div id="export-path"></div><pre class="report-text">${e(text)}</pre>`
      ),
      true
    );
  },

  async export() {
    const result = await post("report");
    el("export-path").textContent = "已保存至 " + result.path;
  },

  async call(id) {
    const entry = page.model.calls.find(row => row.id === Number(id));
    if (!entry) throw Error("未找到该次调用。请刷新账本。");
    const result = entry.status === "ok" ? await read("calls/" + Number(id)).catch(() => null) : null;
    const c = result?.call ?? entry;
    show(
      dialog(
        label(c.role) + " · #" + id,
        `${line("执行方式", providerName(c))}${line("阶段", label(c.role))}${line("模型", c.model)}${line("任务", c.subject)}
          ${costBreakdown(c)}${quoteOrigin(c)}
          ${raw(c, "调用参数、用量与状态")}
          ${
            result
              ? `<h3>结构化返回</h3><pre>${e(JSON.stringify(result.result, null, 2))}</pre>`
              : callout(
                  c.error || (c.status === "ok" ? "无法读取结构化返回，账本详情仍可查阅。" : "暂无完整的结构化返回。")
                )
          }`
      ),
      true
    );
  },

  async checkpoint(id) {
    const s = await read("checkpoints/" + Number(id));
    show(
      dialog(
        "历史检查点 R" + id,
        `${line("课题", s.brief.topic)}${line("阶段", label(s.stage))}
        ${s.paper?.part ? line("稿件内容", s.paper.part === "body" ? "数学正文" : "完整论文") : ""}
        ${s.paper ? paperLinks(page.model, Number(id), s.delivery ? "delivery" : "paper") : ""}
        ${line("引擎", s.engine, true)}<pre>${e(JSON.stringify(s, null, 2))}</pre>`
      ),
      true
    );
  },

  async tex(id) {
    const tex = await api(fileUrl(page.model, "paper", "main.tex", Number(id)), undefined, "GET", "text");
    show(
      dialog(
        "稿件预览 · R" + id,
        `${callout("阅读预览用于核对内容。精确排版请以编译 PDF 为准。")}
        <div class="math">${renderManuscript(tex)}</div>${rawSource(tex)}`
      ),
      true
    );
  },
};

function rawSource(tex) {
  return `<details><summary>源文件</summary><pre>${e(tex)}</pre></details>`;
}
