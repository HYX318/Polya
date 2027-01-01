// A textarea uses UTF-16 offsets and normalizes line endings to LF. Keep the
// original string alongside it so an edit never normalizes unrelated lines.
const encoder = new TextEncoder();
export const cleanLines = text => text.replace(/\r\n?/g, "\n");

export function rawOffset(raw, displayOffset) {
  let normalized = 0;
  let i = 0;
  while (i < raw.length && normalized < displayOffset) {
    if (raw[i] === "\r" && raw[i + 1] === "\n") i++;
    i++;
    normalized++;
  }
  return i;
}

export function byteOffset(raw, displayOffset) {
  const pos = rawOffset(raw, displayOffset);
  if (pos && pos < raw.length && /[\uDC00-\uDFFF]/.test(raw[pos]) && /[\uD800-\uDBFF]/.test(raw[pos - 1])) {
    throw new Error("选区位于一个 Unicode 字符内部，请重新选择。");
  }
  return encoder.encode(raw.slice(0, pos)).length;
}

export function displayOffset(raw, byteIndex) {
  const bytes = encoder.encode(raw);
  if (byteIndex < 0 || byteIndex > bytes.length) throw new Error("源位置已变更，请重新定位。");
  return cleanLines(new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes.slice(0, byteIndex)))
    .length;
}

export function updateRaw(raw, newDisplay) {
  const old = cleanLines(raw);
  if (old === newDisplay) return raw;
  let start = 0,
    oldEnd = old.length,
    newEnd = newDisplay.length;
  while (start < oldEnd && start < newEnd && old[start] === newDisplay[start]) start++;
  while (oldEnd > start && newEnd > start && old[oldEnd - 1] === newDisplay[newEnd - 1]) {
    oldEnd--;
    newEnd--;
  }
  const newline = raw.match(/\r\n|\n|\r/)?.[0] ?? "\n";
  return (
    raw.slice(0, rawOffset(raw, start)) +
    newDisplay.slice(start, newEnd).replace(/\n/g, newline) +
    raw.slice(rawOffset(raw, oldEnd))
  );
}

export function escaped(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]
  );
}

export function revealFile(path, expanded) {
  let slash = path.indexOf("/");
  while (slash >= 0) {
    expanded.add(path.slice(0, slash));
    slash = path.indexOf("/", slash + 1);
  }
}

export function fileTreeRows(files, expanded) {
  // Directory paths are relative to the workspace and distinguish equal names on different branches.
  const children = new Map([["", []]]);
  for (const file of files) {
    let parent = "";
    const parts = file.path.split("/");
    for (const [depth, name] of parts.entries()) {
      const path = parent ? parent + "/" + name : name;
      if (depth === parts.length - 1) {
        children.get(parent).push({ name, path, depth, file });
      } else if (!children.has(path)) {
        children.get(parent).push({ name, path, depth, file: null });
        children.set(path, []);
      }
      parent = path;
    }
  }
  for (const siblings of children.values()) {
    siblings.sort((a, b) => Number(!!a.file) - Number(!!b.file) || a.name.localeCompare(b.name));
  }
  const visible = [],
    pending = [...children.get("")].reverse();
  while (pending.length) {
    const row = pending.pop();
    visible.push(row);
    if (!row.file && expanded.has(row.path)) {
      const branch = children.get(row.path);
      for (let i = branch.length - 1; i >= 0; i--) pending.push(branch[i]);
    }
  }
  return visible;
}

// Reader paragraphs use UTF-16 offsets into the displayed manuscript. Intersect
// each paragraph with its original fragments before converting to UTF-8 bytes.
export function paragraphSourceRanges(locations, paragraphs) {
  const ranges = [];
  for (const { start, end } of paragraphs) {
    if (!Number.isInteger(start) || !Number.isInteger(end) || end <= start) continue;
    for (const loc of locations) {
      const a = Math.max(start, loc.from) - loc.from;
      const b = Math.min(end, loc.to) - loc.from;
      if (a >= b) continue;
      const prefix = loc.text.slice(0, a);
      const byteStart = loc.start + encoder.encode(prefix).length;
      const byteEnd = byteStart + encoder.encode(loc.text.slice(a, b)).length;
      ranges.push({
        file_id: loc.file_id,
        path: loc.path,
        start: byteStart,
        end: byteEnd,
        revision: loc.revision,
        line: loc.line + (prefix.match(/\n/g) || []).length,
      });
    }
  }
  return ranges;
}
// Titles can repeat. A task belongs to the selection only when all frozen
// source coordinates and the manuscript revision match.
export function sameRanges(left, right) {
  const key = range => JSON.stringify([range.file_id, range.start, range.end]);
  const a = new Set(left.map(key));
  return left.length === right.length && a.size === right.length && right.every(r => a.delete(key(r)));
}

export function taskInScope(task, openedId, mainId, revision, ranges) {
  return (
    !!task &&
    (task.id === openedId ||
      (task.main_id === mainId && task.revision === revision && ranges.length > 0 && sameRanges(ranges, task.targets)))
  );
}

export function targetLocation(target, passage = "") {
  let text = target.text || "",
    line = target.line;
  const offset = passage ? text.indexOf(passage) : -1;
  if (offset >= 0 && offset === text.lastIndexOf(passage)) {
    line += text.slice(0, offset).split(/\r\n|\n|\r/).length - 1;
    text = passage;
  }
  const count = text.replace(/(?:\r\n|\n|\r)$/, "").split(/\r\n|\n|\r/).length;
  return target.path + ":" + line + (count > 1 ? "–" + (line + count - 1) : "");
}
