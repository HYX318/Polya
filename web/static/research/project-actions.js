// Manage a project and request confirmation for sensitive operations.
import { api, post, root } from "./client.js";
import { askLeave, close, notify, requireSaved, show } from "./dom.js";
import { loadRoute, updated } from "./navigation.js";
import { launchForm, sourceDialog } from "./setup.js";
import { edits, page } from "./state.js";
import { callout, check, dialog, esc as e, field, line, submit, viaCodex } from "./ui.js";
import { upgradeNotice } from "./views.js";

function editSource(name, id) {
  edits.sourceKey = id;
  show(
    sourceDialog(
      id ? page.model.state.sources[id] : null,
      name === "source-link",
      page.model.doctor?.sources?.[id]?.purpose,
      page.model.config
    ),
    true
  );
}

async function syncProject(name) {
  requireSaved();
  if (
    !window.confirm(
      name === "rescan"
        ? "重新分析当前资料？将重新检查受影响的结论，保留历史与费用。不会自动运行。"
        : page.model.state.legacy_delivery
          ? "保留旧稿与费用，恢复研究时先逐条补查文献，再重新组稿。现在创建检查点吗？"
          : "将已复核的结论退回写作阶段？保留历史稿件和费用，不会自动运行。"
    )
  )
    return;
  await post("sync", { [name]: true });
  return updated("已创建新的研究检查点。", page.model.id + "/overview");
}

function askToLaunch(name) {
  requireSaved();
  if (name === "probe" && viaCodex(page.model.config)) throw Error("Codex 订阅不使用 API 连通测试。");
  show(launchForm(page.model, name === "probe"));
}

export const projectActions = {
  hide() {
    notify("");
  },

  dismiss() {
    close(true);
  },

  async refresh() {
    if (askLeave()) {
      close();
      edits.dirty = false;
      page.token = "";
      edits.modelMenu = {};
      notify("");
      await loadRoute(true);
    }
  },

  async forget(id) {
    if (window.confirm("仅从最近课题移除？本机目录和文件都会保留。")) {
      await api(root + "/" + id, {}, "DELETE");
      await loadRoute(true);
    }
  },

  source: id => editSource("source", id),

  "source-link": id => editSource("source-link", id),

  async "source-ref"(id) {
    await post("sources", { ref: Number(id) });
    return updated("已加入本机资料。尚未授权模型读取。");
  },

  async "remove-source"(id) {
    if (!window.confirm("从当前研究中移除 " + id + " 并重新分析？历史版本与副本将保留。")) return;
    await post("remove-source", { id });
    return updated("已移除当前资料。");
  },

  amend(id) {
    show(
      dialog(
        "修改命题陈述",
        `<input type="hidden" name="claim" value="${e(id)}">${field("statement", id, page.model.state.claims[id].statement, { rows: 6, required: true })}
         ${callout("修改后会撤销此命题及下游结论的复核状态。课题目标保持不变。", "warning")}`,
        submit("保存并重新待证"),
        "amend"
      )
    );
  },

  rescan: () => syncProject("rescan"),

  rewrite: () => syncProject("rewrite"),

  async upgrade() {
    requireSaved();
    if (
      !window.confirm(
        "运行本机离线测试，全部通过后再升级此课题？" + upgradeNotice(page.model.state) + "升级不会调用模型。"
      )
    )
      return;
    notify("正在运行本地测试，请等待结果。", false, 0);
    await post("upgrade");
    return updated("离线测试通过，已更新课题引擎。");
  },

  run: () => askToLaunch("run"),

  probe: () => askToLaunch("probe"),

  async pause() {
    await post("pause");
    return updated("已请求暂停。正在进行的调用结束后会保存状态。");
  },

  async restore(id) {
    if (!window.confirm("从 R" + id + " 新建版本？当前版本和累计费用都会保留。")) return;
    await post("restore", { revision: Number(id) });
    return updated("已恢复为新版本。");
  },

  accept() {
    show(
      dialog(
        "作者验收",
        `${line("课题", page.model.state.brief.topic)}${line("检查点", "R" + page.model.status.revision)}
        ${line("稿件摘要", page.model.state.delivery.digest, true)}
        ${callout("AI 审稿不能保证数学正确性。验收仅记录你对这个版本的决定，不会公开或投稿。", "warning")}
        ${check("confirm", "我已核对原文、证明、审稿与编译稿，确认验收本版本", false, "", true)}`,
        submit("确认验收"),
        "accept"
      )
    );
  },
};
