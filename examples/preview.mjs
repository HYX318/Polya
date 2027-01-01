// Export the same before/after view as the editor without a server or network.
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { comparisonHTML, watchComparisons } from "../web/static/editor/comparison.js";
import { renderManuscript } from "../web/static/shared/reader.js";
import { escaped } from "../web/static/shared/source.js";

const root = new URL("../", import.meta.url);
const read = path => readFile(new URL(path, root), "utf8");
const check = process.argv.includes("--check");
if (!check) await mkdir(new URL("examples/output/", root), { recursive: true });
for (const [folder, title] of [
  ["dini", "Dini 定理"],
  ["uniform-limit", "一致极限定理"],
]) {
  const tex = await read(`examples/${folder}/main.tex`);
  const before = tex.match(/\\begin\{proof\}[\s\S]*?\\end\{proof\}/)[0];
  const after = (await read(`examples/${folder}/after.tex`)).trim();
  const statement = tex.match(/\\begin\{theorem\}[\s\S]*?\\end\{theorem\}/)[0];

  const page = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>${title} · Pólya 润色对照</title>
<style>
${await read("web/static/style.css")}
body{background:#f3f4ed}
#draft-pane{max-width:1480px;margin:0 auto;overflow:visible;padding-top:14px}
.draft-title{font:600 20px/1.4 var(--reading-serif);letter-spacing:-.01em}
.draft-toolbar{padding:12px 0 18px}
.draft-actions{align-items:center}
.context{margin:0 0 1.2rem;padding:.35rem 1rem;border-block:1px solid var(--line)}
.context .paper-prose{max-width:84ch;margin:0 auto}
#draft-pane.clean .draft-column mark{background:none}
@media print{.draft-actions{display:none}.draft-toolbar{position:static}.draft-column .paper-prose{font-size:11pt}.draft-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.draft-column{padding:.7em}}
</style>
</head>
<body>
<main id="draft-pane" aria-label="${title}润色对照">
<div class="draft-toolbar">
 <div class="draft-title">Pólya &nbsp; / &nbsp; ${title} <small>离线示例</small></div>
 <div class="draft-actions">
   <button type="button" id="statement-toggle" aria-expanded="false" aria-controls="statement">定理陈述</button>
   <button type="button" aria-pressed="true" id="toggle">隐藏高亮</button>
   <button type="button" id="tex">复制润色后的 TeX</button>
 </div>
</div>
<section id="statement" class="context" hidden>${renderManuscript(statement)}</section>
${comparisonHTML(before, after)}
<dialog id="source"><form method="dialog"><label for="text">润色后的 TeX</label>
<textarea id="text" rows="18" readonly>${escaped(after)}</textarea>
<button>关闭</button></form></dialog></main>
<script>
const pane = document.getElementById("draft-pane");
${watchComparisons.toString()}
watchComparisons(pane);
const statement = document.getElementById("statement");
const show = document.getElementById("statement-toggle");
show.onclick = () => {
  statement.hidden = !statement.hidden;
  show.setAttribute("aria-expanded", String(!statement.hidden));
};
const toggle = document.getElementById("toggle");
toggle.onclick = () => {
  const off = pane.classList.toggle("clean");
  toggle.textContent = off ? "显示高亮" : "隐藏高亮";
  toggle.setAttribute("aria-pressed", String(!off));
};
const copy = document.getElementById("tex");
copy.onclick = async () => {
  const field = document.getElementById("text");
  try {
    await navigator.clipboard.writeText(field.value);
    copy.textContent = "已复制 TeX";
    setTimeout(() => {copy.textContent = "复制润色后的 TeX"}, 1600);
  } catch {
    document.getElementById("source").showModal();
    field.select();
  }
};
</script>
</body>
</html>`;
  const output = `examples/output/${folder}-comparison.html`;
  if (check) {
    if ((await read(output)) !== page) throw new Error(`${output} 已过期，请运行 make examples。`);
  } else {
    await writeFile(new URL(output, root), page);
  }
}
