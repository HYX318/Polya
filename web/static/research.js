// Bind research controls and start the local workspace router.
import { switchProvider, syncPickers, updatePrices } from "./research/catalog.js";
import { askLeave, close, el, input, notify, panel, serialize, showError } from "./research/dom.js";
import { formActions } from "./research/form-actions.js";
import { save } from "./research/forms.js";
import { pathPreview, problemFile, selectRefs } from "./research/inputs.js";
import { loadRoute, poll } from "./research/navigation.js";
import { projectActions } from "./research/project-actions.js";
import { recordActions } from "./research/record-actions.js";
import { modelInputIssue } from "./research/setup.js";
import { dirtyNow, edits, page } from "./research/state.js";

const actions = { ...formActions, ...recordActions, ...projectActions };

function act(name, id, button) {
  if (Object.hasOwn(actions, name)) return actions[name](id, button);
}
document.addEventListener("click", event => {
  const target = /** @type {Element} */ (event.target);
  const button = /** @type {HTMLElement} */ (target.closest("[data-action]"));
  if (button) {
    event.preventDefault();
    serialize(() => act(button.dataset.action, button.dataset.id, button));
    return;
  }
  if (target.closest(".skip")) {
    event.preventDefault();
    el("content")?.setAttribute("tabindex", "-1");
    el("content")?.focus();
  }
});
document.addEventListener("keydown", event => {
  const target = /** @type {Element} */ (event.target);
  if (["Enter", " "].includes(event.key) && target.matches("g[data-action]")) {
    event.preventDefault();
    target.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  }
});
document.addEventListener("submit", event => {
  event.preventDefault();
  const form = /** @type {HTMLFormElement} */ (event.target);
  serialize(() => save(form));
});
document.addEventListener(
  "invalid",
  event => {
    const field = /** @type {Element} */ (event.target);
    const section = field.closest("details");
    if (section) section.open = true;
  },
  true
);
document.addEventListener("input", event => {
  const target = /** @type {HTMLInputElement} */ (event.target);
  if (target.type === "file") return;
  if (target.name === "model_tex") {
    const checkpoint = target.form?.dataset.form === "brief" ? page.model.state.brief : undefined;
    target.setCustomValidity(modelInputIssue(target.value, checkpoint));
    const notice = /** @type {HTMLElement} */ (target.form?.querySelector("[data-legacy-lock]"));
    if (notice) notice.hidden = target.value.trim() !== checkpoint?.model_tex;
  }
  if (panel.contains(target)) edits.panelDirty = true;
  else if (target.form && target.form.dataset.form !== "diff") edits.dirty = true;
  if (["create", "open"].includes(target.form?.dataset.form)) pathPreview(target.form);
  if (target.name?.startsWith("price.") && target.name !== "price.model") updatePrices();
});
document.addEventListener("change", event => {
  const control = /** @type {HTMLInputElement} */ (event.target);
  if (control.form?.dataset?.form === "config" && control.name === "provider") {
    switchProvider(control.form, control.value);
    return;
  }
  if (
    control.form?.dataset?.form === "config" &&
    ["model", "review_model", "reasoning_effort", "review_reasoning_effort"].includes(control.name)
  ) {
    edits.dirty = true;
    syncPickers(control.name);
  }
  if (control.name === "price.model") {
    if (page.catalog.standard_prices?.[control.value]?.long_threshold)
      control.closest(".prices").querySelector("details").open = true;
    updatePrices();
  }
  if (control.name === "mode") pathPreview(control.form);
  if (control.name === "problem") serialize(() => problemFile(control));
  if (control.name === "refs") serialize(() => selectRefs(control));
  if (control.name === "source-file") {
    edits.panelDirty = true;
    panel.querySelector("[data-filename]").textContent = control.files[0]?.name || "尚未选择文件";
    if (control.files[0]) input(control.form, "allow_api").checked = false;
  }
});
for (const name of ["dragover", "dragleave", "drop"])
  document.addEventListener(name, event => {
    const ev = /** @type {DragEvent} */ (event);
    const target = /** @type {Element} */ (ev.target);
    const box = target.closest("[data-drop]");
    if (ev.dataTransfer?.types.includes("Files")) ev.preventDefault();
    if (!box) return;
    ev.preventDefault();
    box.classList.toggle("hover", name === "dragover");
    if (name !== "drop") return;
    const dest = box.querySelector("input");
    if (page.busy || dest.matches(":disabled")) return;
    if (!dest.multiple && ev.dataTransfer.files.length !== 1) return showError(Error("请一次选择一个文件。"));
    dest.files = ev.dataTransfer.files;
    dest.dispatchEvent(new Event("change", { bubbles: true }));
  });
panel.addEventListener("cancel", event => {
  event.preventDefault();
  if (!page.busy) close(true);
});
window.addEventListener("beforeunload", event => {
  if (dirtyNow()) {
    event.preventDefault();
    event.returnValue = true;
  }
});
window.addEventListener("hashchange", () => {
  if (page.busy || !askLeave()) {
    history.replaceState(null, "", "#" + page.route);
    return;
  }
  close();
  edits.dirty = false;
  notify("");
  loadRoute();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) poll();
});
setInterval(poll, 3500);
loadRoute();
