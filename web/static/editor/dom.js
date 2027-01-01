// Shared controls, notices and modal dialogs.
import { escaped as h } from "../shared/source.js";

export const el = id => document.getElementById(id);
export const input = id => /** @type {HTMLInputElement} */ (el(id));
export const select = id => /** @type {HTMLSelectElement} */ (el(id));
export const area = id => /** @type {HTMLTextAreaElement} */ (el(id));
export const button = id => /** @type {HTMLButtonElement} */ (el(id));
export const toggle = (id, visible) => {
  el(id).hidden = !visible;
};

export const html = (id, markup) => {
  el(id).innerHTML = markup;
};

export const label = (id, txt) => {
  el(id).textContent = txt;
};

export const editor = area("editor");
export const dialog = /** @type {HTMLDialogElement} */ (el("dialog"));
let noticeTimer;

export function message(text, bad = false) {
  label("notice", text);
  el("notice").classList.toggle("problem", bad);
  toggle("notice", true);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => toggle("notice", false), bad ? 9500 : 4000);
}

export const run = fn =>
  Promise.resolve()
    .then(fn)
    .catch(e => message(e.message || String(e), true));

export function modal(title, body, actions = [["关闭", "close"]]) {
  if (dialog.open) dialog.close();
  label("dialog-title", title);
  html("dialog-body", body);
  html(
    "dialog-actions",
    actions
      .map(
        ([name, key], i) =>
          `<button type="button" data-value="${h(key)}" class="${
            i === actions.length - 1 ? "primary" : ""
          }">${h(name)}</button>`
      )
      .join("")
  );
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise(resolve => dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true }));
}
