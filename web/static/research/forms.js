// Validate and submit author forms. Launch requires a single-use confirmation.
import { api, post, read, root } from "./client.js";
import { close, input, show } from "./dom.js";
import { fileData } from "./inputs.js";
import { pairingError } from "./models.js";
import { loadRoute, updated } from "./navigation.js";
import { confirmation, readBrief, readConfig, readSource, sameFields, scopeChanged, text } from "./setup.js";
import { edits, page } from "./state.js";
import { dialog, exhaustive, providerName, viaCodex } from "./ui.js";
import { recordDiff } from "./views.js";

async function prepare(options) {
  const result = await post("prepare", options);
  edits.ticket = result.ticket;
  show(confirmation(page.model, result.terms));
}

export async function save(form) {
  const data = new FormData(form);
  const val = key => text(data, key);
  switch (form.dataset.form) {
    case "open":
    case "create": {
      const creating = form.dataset.form === "create";
      const body = { path: val("path") };
      if (creating) {
        body["brief"] = readBrief(data);
        if (val("mode") === "child") body["child"] = val("child");
        if (edits.refs.length) body["refs"] = await Promise.all(edits.refs.map(file => fileData(file, true)));
      }
      const result = await api(root + "/" + form.dataset.form, body);
      return updated(
        creating ? "课题已保存到本机。尚未启动研究。" : "已打开本机课题。",
        result.id + (creating ? "/sources/setup" : "/overview")
      );
    }
    case "brief": {
      const brief = readBrief(data, page.model.state.brief);
      if (sameFields(brief, page.model.state.brief) && sameFields(brief, page.model.brief))
        return updated("课题设置没有变化。", page.model.id + "/overview");
      if (sameFields(brief, page.model.state.brief) && !window.confirm("确认用当前检查点替换磁盘上未同步的课题修改？"))
        return;
      const goal = scopeChanged(brief, page.model.state.brief);
      if (
        goal &&
        !window.confirm(
          "目标、模型、约束或核查范围已改变。保存后将重新研究，旧路线、命题与审稿结论不再沿用。保留历史版本、资料与费用记录。确认保存？"
        )
      )
        return;
      await post("brief", { brief, accept_goal: goal });
      return updated("已保存，受影响的结论将重新检查。", page.model.id + "/overview");
    }
    case "source": {
      const source = readSource(data, !!edits.sourceKey);
      const picker = input(form, "source-file");
      const file = await fileData(picker?.files[0]);
      if (picker && !edits.sourceKey && !file) throw Error("请选择一份本地原文。");
      if (
        edits.sourceKey &&
        !window.confirm("确认更新 " + edits.sourceKey + " 的资料或授权？依赖旧版本的结论需要重新核查。")
      )
        return;
      await post("sources", { source, file, replace: !!edits.sourceKey });
      return updated("资料已保存到本机。未发送给模型。");
    }
    case "amend":
      await post("amend", { revision: page.model.status.revision, claim: val("claim"), statement: val("statement") });
      return updated("已修改陈述。请查看需重查的命题。");
    case "config": {
      const config = readConfig(
        data,
        page.catalog.roles,
        page.catalog.standard_prices,
        edits.modelMenu.catalog,
        page.model.config
      );
      if (viaCodex(config) !== viaCodex(edits.modelMenu)) throw Error("执行方式已改变，请重新选择模型。");
      if (viaCodex(config) && edits.modelMenu.pending) throw Error("正在核对 Codex 目录，请稍候。");
      const problem = pairingError(config, page.model.config, edits.modelMenu.catalog);
      if (problem) throw Error(problem);
      if (
        exhaustive(config) &&
        !exhaustive(page.model.config) &&
        !window.confirm(
          "确认开启逐项核查？下次运行可能在探索前花费大量步骤和 " +
            providerName(config) +
            " 额度研读授权文献、核对候选证据。"
        )
      )
        return;
      await post("config", { config });
      return updated("配置已保存，尚未发起调用。", page.model.setup ? page.model.id + "/overview/setup" : "");
    }
    case "diff": {
      const result = await read("diff/" + val("first") + "/" + val("second"));
      show(dialog("R" + val("first") + " → R" + val("second"), recordDiff(result.text)), true);
      return;
    }
    case "test-limits":
      return prepare({ action: "probe", max_tokens: Number(val("max_tokens")), max_usd: val("max_usd") });
    case "run-limits":
      return prepare({ action: page.model.start, max_steps: val("max_steps") ? Number(val("max_steps")) : null });
    case "launch": {
      if (!edits.ticket || !data.has("confirm")) throw Error("请核对并明确确认授权。");
      const pass = edits.ticket;
      edits.ticket = null;
      let result;
      try {
        result = await post("launch", { confirmed: true, ticket: pass });
      } catch (error) {
        close();
        await loadRoute(true);
        throw error;
      }
      return updated(
        result.pid ? "已启动后台研究。可随时查看进度或请求暂停。" : "单次连通测试已完成，费用已计入课题。"
      );
    }
    case "accept":
      await post("accept", { revision: page.model.status.revision, confirmed: data.has("confirm") });
      return updated("作者验收已记录，仅适用于当前版本。");
  }
}
