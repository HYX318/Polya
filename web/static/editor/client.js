// Same-origin JSON requests scoped to the active workspace.
import { desk } from "./state.js";

export const scoped = (path, w = desk.workspace) => "/api/workspaces/" + encodeURIComponent(w.id) + "/" + path;
export const fileURL = f => scoped("raw/" + encodeURIComponent(f));

export async function api(url, method = "GET", body = undefined) {
  const res = await fetch(url, {
    method,
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(method !== "GET" ? { "X-Polya-Token": desk.session?.token || "" } : {}),
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw Object.assign(new Error(data.message || data.error?.message || data.detail || data.error || "请求失败"), {
      status: res.status,
    });
  }
  return data;
}
