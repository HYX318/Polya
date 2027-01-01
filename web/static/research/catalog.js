// Model menus and provider-specific drafts. Refresh only the current menu.
import { api, root } from "./client.js";
import { el, input, notify, view, visibleForm } from "./dom.js";
import { focusRow } from "./inputs.js";
import { effectiveModels, modelOptions, modelPickers, readModels, resetIncompatible } from "./models.js";
import { priceGuide, priceRow } from "./setup.js";
import { edits, page } from "./state.js";
import { viaCodex } from "./ui.js";

export function switchProvider(form, provider) {
  if (provider === edits.modelMenu.provider || !["codex", "openai"].includes(provider)) return;
  edits.dirty = true;
  edits.ticket = null;
  const old = edits.modelMenu.provider || "openai";
  edits.providerDrafts[old] = { ...readModels(new FormData(form)), provider: old };
  edits.modelMenu = { provider };
  for (const panel of view.querySelectorAll("[data-openai],[data-codex]")) {
    const hide = !panel.hasAttribute("data-" + provider);
    panel.toggleAttribute("hidden", hide);
    if (panel.tagName === "FIELDSET") panel.toggleAttribute("disabled", hide);
  }
  const choices = edits.providerDrafts[provider] || {
    provider,
    model: "",
    review_model: "",
    reasoning_effort: null,
    review_reasoning_effort: null,
  };
  void loadModels(false, choices);
}

export function syncPickers(changed = "", choices = undefined) {
  const area = el("model-pickers");
  if (!area || !page.model?.config || page.tab !== "settings") return;
  const form = visibleForm(),
    data = new FormData(form);
  const current = choices || {
    ...(data.has("model") ? readModels(data) : page.model.config),
    provider: edits.modelMenu.provider,
  };
  const message = resetIncompatible(current, changed, edits.modelMenu.catalog);
  if (message) notify(message);
  const focus = /** @type {HTMLSelectElement} */ (document.activeElement);
  const name = focus && area.contains(focus) ? focus.name : "";
  area.innerHTML = modelPickers(
    current,
    edits.modelMenu,
    page.model.config,
    viaCodex(page.model.config) ? "ok" : page.model.doctor.checks.credentials
  );
  if (!viaCodex(edits.modelMenu)) updatePrices(choices ? new FormData(form) : data);
  if (name) input(form, name)?.focus({ preventScroll: true });
  if (!changed && !viaCodex(edits.modelMenu))
    for (const select of form.querySelectorAll('select[name="price.model"]')) {
      const field = /** @type {HTMLSelectElement} */ (select);
      field.innerHTML = modelOptions(field.value, "选择模型", edits.modelMenu.catalog, true);
    }
}

export async function loadModels(refresh = false, choices = undefined) {
  const menu = edits.modelMenu;
  if (menu.pending) return;
  menu.pending = true;
  menu.error = "";
  if (choices) syncPickers("provider", choices);
  else if (refresh) syncPickers();
  try {
    const request = viaCodex(menu) ? { provider: "codex" } : {};
    if (refresh) request["refresh"] = true;
    menu.catalog = await api(root + "/models", request);
  } catch (err) {
    menu.error = err.message || "请检查本机服务后刷新目录。";
  } finally {
    menu.pending = false;
    if (menu === edits.modelMenu) syncPickers();
  }
}

export function updatePrices(data = new FormData(visibleForm())) {
  const guide = el("price-guide");
  if (!guide || !page.model?.config || page.tab !== "settings" || viaCodex(edits.modelMenu)) return;
  const editable = data.has("model");
  guide.innerHTML = priceGuide(
    editable ? readModels(data) : page.model.config,
    edits.modelMenu.catalog,
    page.catalog.standard_prices,
    page.catalog.pricing,
    editable ? data : undefined
  );
}

export function fillPrices() {
  const d = new FormData(visibleForm());
  const { model, review_model } = effectiveModels(readModels(d), edits.modelMenu.catalog);
  const existing = d.getAll("price.model");
  const selected = [...new Set([model, review_model])].filter(Boolean);
  if (!selected.length) throw Error("请先选择模型，或刷新目录读取环境配置。");
  const missing = selected.filter(
    id => !Object.hasOwn(page.catalog.standard_prices || {}, id) && !existing.includes(id)
  );
  for (const name of missing) focusRow("prices", priceRow(name, {}, edits.modelMenu.catalog));
  if (!missing.length) notify("已匹配 Standard 或已有单价行，无需新增。");
}
