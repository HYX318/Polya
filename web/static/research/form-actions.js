// Edit the local draft, choose a directory or adjust model prices.
import { fillPrices, loadModels, updatePrices } from "./catalog.js";
import { api, root } from "./client.js";
import { close, el, input, notify, show, visibleForm } from "./dom.js";
import { focusRow, pathPreview, stageRefs } from "./inputs.js";
import {
  briefFields,
  groups,
  member,
  periodicDraft,
  periodicPreview,
  priceRow,
  readBrief,
  sameFields,
} from "./setup.js";
import { edits, page } from "./state.js";
import { action, callout } from "./ui.js";

function editModel(name) {
  if (!page.model || page.tab !== "brief" || page.model.brief?.topic !== page.catalog.template?.topic) return;
  const form = visibleForm();
  if (!form.reportValidity()) return;
  const before = readBrief(new FormData(form), page.model.state.brief);
  const draft = periodicDraft(before, page.catalog.template);
  if (!draft) throw Error("当前课题名称与非局部扩散模板不一致，请手动设置模型。");
  if (name === "preview-model") {
    if (sameFields(before, draft)) return notify("表单中已有这份时空周期修订。");
    show(periodicPreview(before, draft), true);
    return;
  }
  close();
  el("brief-fields").outerHTML = briefFields(draft);
  edits.dirty = true;
  input(form, "model_tex").focus();
  notify("已填入本地草稿。请核对目标、背景、模型定义与核查情形，尚未保存。");
}

export const formActions = {
  async pick() {
    const form = visibleForm();
    const kind = input(form, "mode")?.value === "child" ? "research-parent" : "research-folder";
    const { path } = await api("/api/pick-folder", { kind });
    if (path) {
      input(form, "path").value = path;
      pathPreview(form);
      edits.dirty = true;
    }
  },

  async directories() {
    const path = input(visibleForm(), "path").value;
    const { entries } = await api(root + "/directories", { path });
    if (path !== input(visibleForm(), "path").value) return;
    el("matches").innerHTML = entries.length
      ? entries.map(row => action("select-directory", row.name, "folder", "bare", row.path)).join("")
      : callout("下一层没有发现课题。若当前目录本身就是课题，请直接打开。");
  },

  "select-directory"(id) {
    input(visibleForm(), "path").value = id;
    el("matches").innerHTML = "";
    edits.dirty = true;
  },

  "preview-model": () => editModel("preview-model"),

  "apply-model": () => editModel("apply-model"),

  template() {
    if (
      (input(visibleForm(), "topic").value || input(visibleForm(), "goal").value) &&
      !window.confirm("用非局部扩散模板替换当前问题和条件？保留所选目录。")
    )
      return;
    el("brief-fields").outerHTML = briefFields(page.catalog.template);
    edits.dirty = true;
    input(visibleForm(), "topic").focus();
  },

  "add-row"(id) {
    if (Object.hasOwn(groups, id)) focusRow(id, member(id));
  },

  "refresh-models"() {
    void loadModels(true);
  },

  "add-price"() {
    focusRow("prices", priceRow("", {}, edits.modelMenu.catalog, page.catalog.standard_prices));
  },

  "fill-prices"() {
    fillPrices();
  },

  "drop-row"(_id, button) {
    const row = button.closest(".data-row");
    row?.remove();
    edits.dirty = true;
    if (row?.classList.contains("prices")) updatePrices();
  },

  "drop-ref"(id) {
    stageRefs(edits.refs.filter((_, i) => i !== Number(id)));
  },
};
