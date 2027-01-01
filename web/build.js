// Publish only the dependencies of the two browser entry points. There is no
// bundling step, so relative imports must work identically from static/ and dist/.
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, readFileSync, realpathSync } from "node:fs";
import { dirname, join, posix, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const web = dirname(fileURLToPath(import.meta.url));
const source = realpathSync(join(web, "static"));
const target = resolve(process.argv[2] || join(web, "dist"));
const assets = new Set(["vendor/KATEX-LICENSE.txt"]);
const visiting = new Set();

function visit(name) {
  if (assets.has(name)) return;
  if (visiting.has(name)) throw new Error("Circular browser import: " + [...visiting, name].join(" -> "));
  const path = realpathSync(join(source, name));
  if (path !== join(source, name) || !path.startsWith(source + sep)) throw new Error("Invalid asset " + name);
  visiting.add(name);
  if (name.endsWith(".js")) {
    const check = spawnSync(process.execPath, ["--check", path], { stdio: "inherit" });
    if (check.status !== 0) throw new Error("Invalid script " + name);
    const script = ts.createSourceFile(name, readFileSync(path, "utf8"), ts.ScriptTarget.ESNext);
    for (const declaration of script.statements) {
      if (!(ts.isImportDeclaration(declaration) || ts.isExportDeclaration(declaration))) continue;
      const specifier = declaration.moduleSpecifier?.text;
      if (!specifier) continue;
      if (!specifier.startsWith("./") && !specifier.startsWith("../")) throw new Error("Non-local import " + specifier);
      visit(posix.join(posix.dirname(name), specifier));
    }
  }
  if (name.endsWith(".css")) {
    for (const match of readFileSync(path, "utf8").matchAll(/url\(["']?\/([^"')]+)["']?\)/g)) visit(match[1]);
  }
  visiting.delete(name);
  assets.add(name);
}

for (const [page, script] of [
  ["index.html", "app.js"],
  ["research.html", "research.js"],
]) {
  const template = readFileSync(join(source, page), "utf8");
  if (!template.includes('src="/' + script + '"')) throw new Error(page + " 缺少资源 " + script);
  visit(page);
  for (const match of template.matchAll(/(?:src|href)="\/([^"]+\.(?:js|css|svg|png|ico))"/g)) visit(match[1]);
}
for (const name of assets) {
  const output = join(target, name);
  mkdirSync(dirname(output), { recursive: true });
  copyFileSync(join(source, name), output);
}
console.log("Built " + assets.size + " static assets in " + target);
