// Research workspace controls, dialogs and exclusive actions.
import { dirtyNow, edits, page } from "./state.js";
import { esc as e, iconButton } from "./ui.js";

export const el = id => document.getElementById(id);
export const panel = /** @type {HTMLDialogElement} */ (el("panel"));
export const view = el("desk-view");
export const input = (form, key) => /** @type {HTMLInputElement} */ (form.elements.namedItem(key));
export const visibleForm = () => /** @type {HTMLFormElement} */ (view.querySelector("form"));
let noticeTimer;

export function notify(message, error = false, duration = 4200) {
  clearTimeout(noticeTimer);
  const area = el("notice");
  area.hidden = !message;
  area.classList.toggle("failure", error);
  area.innerHTML = message ? `<span>${e(message)}</span>${iconButton("hide", "关闭通知", "close")}` : "";
  if (!error && duration)
    noticeTimer = setTimeout(() => {
      area.hidden = true;
    }, duration);
}

export function showError(error) {
  const message = error.message || "本机操作未完成，请刷新。";
  if (panel.open) {
    panel.querySelector(".inline-error")?.remove();
    const box = document.createElement("div");
    box.className = "inline-error";
    box.setAttribute("role", "alert");
    box.textContent = message;
    panel.querySelector(".dialog-body").prepend(box);
    box.scrollIntoView({ block: "nearest" });
  } else notify(message, true);
}

export async function serialize(fn) {
  if (page.busy || page.loading) return;
  page.busy = true;
  document.body.setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (err) {
    showError(err);
  } finally {
    page.busy = false;
    document.body.removeAttribute("aria-busy");
  }
}

export function show(contents, wide = false) {
  panel.innerHTML = contents;
  panel.classList.toggle("wide-dialog", wide);
  edits.panelDirty = false;
  if (!panel.open) panel.showModal();
  panel.scrollTop = 0;
  const first = /** @type {HTMLElement} */ (
    panel.querySelector(
      'input[name="source-file"],input:not(.sr):not([type=checkbox]):not([type=hidden]):not([readonly]),textarea'
    )
  );
  first?.focus({ preventScroll: true });
}

export function close(ask = false) {
  if (ask && edits.panelDirty && !window.confirm("放弃尚未保存的表单内容？")) return false;
  if (panel.open) panel.close();
  edits.panelDirty = false;
  edits.ticket = null;
  edits.sourceKey = "";
  panel.innerHTML = "";
  return true;
}

export function askLeave() {
  return !dirtyNow() || window.confirm("有尚未保存的修改。确认离开并放弃这些内容？");
}

export function requireSaved() {
  if (edits.dirty) throw Error("请先保存当前表单，再核对启动条件。");
}
