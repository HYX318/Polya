// PDF compilation, diagnostics and workspace preferences.
import { escaped as h } from "../shared/source.js";
import { api, scoped } from "./client.js";
import { area, button, editor, input, label, message, modal, select, toggle } from "./dom.js";
import { openFile, refreshOutline } from "./files.js";
import { renderPDF, renderReader, setView } from "./preview.js";
import { buffer, desk, dirty, pdf, trackedSource } from "./state.js";

export async function refreshBuild(epoch = desk.epoch) {
  const b = await api(scoped("builds"));
  if (epoch !== desk.epoch) return;
  pdf.build = b || {};
  showBuild();
}

export function showBuild() {
  const compilable = trackedSource()?.main_candidate;
  const desc = {
    idle: "尚未编译",
    none: "尚未编译",
    success: "编译完成",
    completed: "编译完成",
    failed: "编译失败",
    running: "编译中",
    unavailable: "缺少 TeX 引擎",
  };
  label(
    "build-status",
    !compilable
      ? "独立 TeX 文件 · 无需编译"
      : pdf.building
        ? "编译中…"
        : (desc[pdf.build.status] || pdf.build.status || "尚未编译") + (pdf.build.stale ? " · PDF 已过期" : "")
  );
  toggle("build-details", !!(pdf.build.errors?.length || pdf.build.log));
  button("compile").disabled = pdf.building || !compilable || !desk.session?.engines?.length;
  button("compile").title = compilable ? "编译 " + trackedSource().path : "编译 PDF 需要含 documentclass 的主文件";
  if (desk.view === "pdf" || desk.view === "split") renderPDF();
  if (desk.view === "reader") renderReader();
}

export async function compilePDF() {
  if (pdf.building) return;
  if (!trackedSource()?.main_candidate || !desk.session.engines.length)
    throw new Error("请选择主文件并安装 TeX 引擎。");
  if (dirty() || buffer.external) throw new Error("请先保存或合并当前编辑再编译。");
  const epoch = desk.epoch;
  if (
    (await modal(
      "编译本地稿件",
      `<p>仅编译你信任的论文项目。本次使用 ${h(select("engine").value)} 编译 ${h(
        desk.files.find(x => x.id === desk.workspace.main_id)?.path
      )}。</p>`,
      [
        ["取消", "cancel"],
        ["信任并编译", "build"],
      ]
    )) !== "build"
  )
    return;
  if (epoch !== desk.epoch) return;
  pdf.building = true;
  showBuild();
  try {
    const b = await api(scoped("builds"), "POST", { engine: select("engine").value, trusted: true });
    if (epoch !== desk.epoch) return;
    pdf.build = b;
    pdf.active = "";
    pdf.shown = "";
    await refreshBuild(epoch);
    if (epoch !== desk.epoch) return;
    if (pdf.build.pdf_url) {
      setView("pdf");
      await refreshOutline(epoch);
    }
    if (epoch === desk.epoch && pdf.build.status === "failed") await logDialog();
  } finally {
    if (epoch === desk.epoch) {
      pdf.building = false;
      showBuild();
    }
  }
}

export async function logDialog() {
  const errors = pdf.build.errors || [];
  const val = await modal(
    "编译记录",
    `<p>${h(pdf.build.status)}</p>${errors
      .map(
        (e, i) =>
          `<p class="error">${
            e.path ? `<button data-log="${i}" type="button">${h(e.path)}:${h(e.line)}</button> ` : ""
          }${h(e.message || e)}</p>`
      )
      .join("")}${pdf.build.log ? `<pre class="detail">${h(pdf.build.log)}</pre>` : ""}`
  );
  if (val.startsWith("loc:")) {
    const e = errors[Number(val.slice(4))],
      f = desk.files.find(f => f.path === e.path);
    if (f) {
      await openFile(f.id);
      if (buffer.file?.id === f.id) {
        setView("source");
        const pos = editor.value
          .split("\n")
          .slice(0, Math.max(0, e.line - 1))
          .join("\n").length;
        editor.focus();
        editor.setSelectionRange(pos, pos);
        editor.scrollTop = Math.max(0, (e.line - 3) * parseFloat(getComputedStyle(editor).lineHeight));
      }
    }
  }
}

export async function optionsDialog() {
  const epoch = desk.epoch;
  const cfg = await api(scoped("preferences"));
  if (epoch !== desk.epoch) return;
  const v = await modal(
    "写作偏好",
    `<label for="pref-paper">本篇约定</label><textarea id="pref-paper" rows="5">${h(
      cfg.paper
    )}</textarea><label for="pref-global">长期偏好</label><textarea id="pref-global" rows="5">${h(
      cfg.global
    )}</textarea><label class="check"><input id="auto" type="checkbox" ${
      cfg.auto_compile ? "checked" : ""
    } ${trackedSource()?.main_candidate ? "" : "disabled"}> 写回后打开编译确认</label>`,
    [
      ["取消", "cancel"],
      ["保存偏好", "save"],
    ]
  );
  if (v === "save" && epoch === desk.epoch) {
    const prefs = await api(scoped("preferences"), "PUT", {
      paper: area("pref-paper").value,
      global: area("pref-global").value,
      auto_compile: input("auto").checked,
    });
    if (epoch !== desk.epoch) return;
    desk.prefs = prefs;
    message("已保存偏好");
  }
}
