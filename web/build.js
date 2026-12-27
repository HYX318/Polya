// The app also runs directly from these sources. This builds a deployable
// static directory without a bundler or any network request.
import {mkdir, copyFile, readFile} from "node:fs/promises";
import {resolve, dirname} from "node:path";
import {fileURLToPath} from "node:url";
import {spawnSync} from "node:child_process";
const root = dirname(fileURLToPath(import.meta.url));
const target = resolve(process.argv[2] || root + "/dist");
const assets = ["index.html", "style.css", "source.js", "app.js", "reader.js", "draft.js", "comparison.js",
                "research.html", "portal.css", "research.css", "waves.svg", "research.js",
                "research-ui.js", "research-setup.js", "research-models.js", "research-views.js", "research-records.js",
                "vendor/katex.js", "vendor/KATEX-LICENSE.txt"];
for (const name of assets.filter(f => f.endsWith(".js"))) {
  const result = spawnSync(process.execPath, ["--check", resolve(root, name)], {stdio: "inherit"});
  if (result.status !== 0)
    process.exit(result.status || 1);
}
for (const [page, resources] of [["index.html", ["style.css","portal.css","app.js"]],
                                 ["research.html", ["portal.css","research.css","research.js"]]]) {
  const template = await readFile(resolve(root, page), "utf8");
  for (const f of resources)
    if (!template.includes("\"/" + f + "\""))
      throw new Error(page + " 缺少资源 " + f);
}
await mkdir(resolve(target, "vendor"), {recursive: true});
await Promise.all(assets.map(f => copyFile(resolve(root, f), resolve(target, f))));
console.log("Built " + assets.length + " static assets in " + target);
