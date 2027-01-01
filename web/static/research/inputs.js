// Local problem files, reference staging and form rows.
import { api, root } from "./client.js";
import { el, input, notify, view } from "./dom.js";
import { briefFields, mergeRefs, pendingRefs } from "./setup.js";
import { edits } from "./state.js";

export function pathPreview(form) {
  const child = input(form, "child");
  if (!child) {
    if (el("matches")) el("matches").innerHTML = "";
    return;
  }
  const creating = input(form, "mode").value === "child";
  form.querySelector("[data-child]").hidden = !creating;
  form.querySelector(".path-select .field span").textContent = creating ? "上级目录 *" : "空目录或新目录 *";
  child.required = creating;
  child.disabled = !creating;
  const base = input(form, "path").value;
  el("resolved").textContent = base
    ? base.replace(/\/$/, "") + (creating ? "/" + (child.value || "…") : "")
    : "请先选择目录";
}

export function stageRefs(files) {
  edits.refs = files;
  el("pending-refs").innerHTML = pendingRefs(files);
  el("copy-summary").textContent = files.length ? "创建本地课题并复制 " + files.length + " 个文件" : "仅创建本地课题";
  edits.dirty = true;
}

export async function selectRefs(control) {
  const selected = Array.from(control.files);
  control.value = "";
  if (!selected.length) return;
  const merged = await mergeRefs(edits.refs, selected);
  const skipped = edits.refs.length + selected.length - merged.length;
  stageRefs(merged);
  notify(skipped ? "已跳过 " + skipped + " 个名称和内容均相同的文件。" : "");
}

export async function fileData(file, reference = false) {
  if (!file?.name) return null;
  if (!reference && (!file.size || file.size > (/\.pdf$/i.test(file.name) ? 32 : 1) * 1024 * 1024))
    throw Error("请检查文件大小。PDF 上限 32 MiB，其他文件上限 1 MiB，文件不能为空。");
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = reader.onabort = () => reject(Error("无法读取 " + file.name + "，请重新选择。"));
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.readAsDataURL(file);
  });
  return { data, name: file.name };
}

export async function problemFile(control) {
  const file = control.files[0];
  if (!file) return;
  control.value = "";
  const result = await api(root + "/parse", { file: await fileData(file) });
  const form = control.form;
  if (result.brief && !window.confirm("将表单中的课题内容替换为导入的 JSON？保留所选目录。")) return;
  const creating = form.dataset.form === "create";
  if (creating) stageRefs(await mergeRefs(edits.refs, [file]));
  if (result.brief) {
    el("brief-fields").outerHTML = briefFields(result.brief);
  } else {
    if (!input(form, "topic").value.trim()) input(form, "topic").value = result.title;
    const goal = input(form, "goal");
    const target = goal.value.trim() ? input(form, "background") : goal;
    target.value = (target.value ? target.value + "\n\n" : "") + result.text;
    target.focus();
  }
  edits.dirty = true;
  notify("已在本机提取文字，请核对表单。" + (creating ? "原件已列入参考文件，可单独移除。" : ""));
}

export function focusRow(group, markup) {
  const list = view.querySelector('[data-list="' + group + '"]');
  list.insertAdjacentHTML("beforeend", markup);
  const control = /** @type {HTMLElement} */ (list.lastElementChild.querySelector("input,textarea,select"));
  control.focus();
  edits.dirty = true;
}
