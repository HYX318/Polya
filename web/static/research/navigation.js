// Route loading, rendering and polling while protecting unsaved edits.
import { loadModels } from "./catalog.js";
import { api, current, read, root } from "./client.js";
import { close, el, notify, panel, showError, view } from "./dom.js";
import { home, newPage, openPage, sameFields } from "./setup.js";
import { dirtyNow, edits, page } from "./state.js";
import { action, empty, label, link } from "./ui.js";
import { desk, tabs, toolbar } from "./views.js";

let polling = false;
let generation = 0;

function paint(model, preserve = false) {
  const y = window.scrollY;
  const open = preserve
    ? [...view.querySelectorAll("details")].map((d, i) => (d.open ? i : -1)).filter(i => i !== -1)
    : [];
  page.model = model;
  edits.dirty = false;
  el("desk-tools").innerHTML = toolbar(page.model);
  const activeTitle = page.model
    ? page.model.state.brief.topic
    : page.tab === "new"
      ? "新建课题"
      : page.tab === "open"
        ? "打开研究目录"
        : "科研工作台";
  document.title = activeTitle + " · Pólya";
  edits.providerDrafts = {};
  if (page.model?.config && page.tab === "settings") {
    const provider = page.model.config.provider || "openai";
    if (edits.modelMenu.provider !== provider) edits.modelMenu = { provider };
    if (!edits.modelMenu.catalog && !edits.modelMenu.error) void loadModels();
  }
  view.innerHTML = page.model
    ? desk(page.model, page.tab, page.catalog, edits.modelMenu)
    : page.tab === "new"
      ? newPage(page.catalog)
      : page.tab === "open"
        ? openPage()
        : home(page.catalog);
  if (preserve) {
    view.querySelectorAll("details").forEach((d, i) => {
      if (open.includes(i)) d.open = true;
    });
  }
  const currentLink = /** @type {HTMLElement} */ (view.querySelector('nav [aria-current="page"]'));
  if (currentLink && innerWidth <= 880) currentLink.parentElement.scrollLeft = currentLink.offsetLeft - 24;
  window.scrollTo(0, preserve ? y : 0);
  if (page.model)
    el("announcements").textContent =
      label(page.model.status.status) + "，" + label(page.model.state.stage) + "，检查点 " + page.model.status.revision;
}

export async function loadRoute(preserve = false) {
  const gen = ++generation;
  edits.refs = [];
  page.loading = true;
  page.route = location.hash.slice(1);
  const [id, t, step] = page.route.split("/");
  if (!preserve) {
    el("desk-tools").innerHTML = "";
    view.innerHTML = '<main class="landing"><p class="loading">正在读取本机记录…</p></main>';
    page.model = null;
  }
  try {
    if (!page.token) page.token = (await api(root + "/session")).token;
    const hasId = /^[0-9a-f]{24}$/.test(id);
    if (!page.catalog || !hasId) page.catalog = await api(root);
    const data = /** @type {import("../../contracts").ResearchOverview | null} */ (
      hasId ? await api(root + "/" + id) : null
    );
    if (gen !== generation) return;
    page.tab = hasId ? (Object.hasOwn(tabs, t) ? t : "overview") : id;
    paint(hasId ? { ...data, id, setup: step === "setup" } : null, preserve);
  } catch (error) {
    if (gen !== generation) return;
    if (preserve && page.model) {
      showError(error);
      return;
    }
    view.innerHTML = `<main class="landing">${empty(
      "未能打开课题",
      error.message,
      "alert",
      `<div class="buttons">${link("#", "所有课题", "back")}${link("#open", "重新选择目录", "folder")}${action("refresh", "重试", "refresh")}</div>`
    )}</main>`;
  } finally {
    if (gen === generation) page.loading = false;
  }
}

async function go(hash, replace = false) {
  close();
  edits.dirty = false;
  history[replace ? "replaceState" : "pushState"](null, "", "#" + hash);
  await loadRoute();
}

export async function updated(message, hash = "") {
  close();
  edits.dirty = false;
  if (hash) await go(hash);
  else await loadRoute(true);
  notify(message);
}

export async function poll() {
  if (!page.model || document.hidden || page.busy || page.loading || polling) return;
  const old = page.model,
    gen = generation;
  polling = true;
  try {
    const changed = /** @type {import("../../contracts").ResearchActivity} */ (await read("activity"));
    if (gen !== generation || page.model !== old || page.busy || sameFields(changed, old.activity)) return;
    const canPaint = () =>
      !page.busy && !page.loading && gen === generation && page.model === old && !dirtyNow() && !panel.open;
    if (!canPaint()) {
      if (el("stale")) el("stale").hidden = false;
      return;
    }
    const data = await api(current());
    if (canPaint()) paint({ ...data, id: old.id, setup: old.setup }, true);
  } catch (err) {
    if (gen === generation && !el("notice").hidden) return;
    if (gen === generation) notify("无法更新进度。请检查本机服务和课题目录后刷新。", true);
  } finally {
    polling = false;
  }
}
