// Same-origin research requests. Mutations carry the displayed checkpoint stamp.
import { page } from "./state.js";

export const root = "/api/research";
export const current = () => root + "/" + page.model.id;

export async function api(path, body, method = body === undefined ? "GET" : "POST", format = "json") {
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    cache: "no-store",
    headers: body === undefined ? {} : { "Content-Type": "application/json", "X-Polya-Token": page.token },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const message = await response.json().catch(() => ({}));
    throw Error(message.error || "本机服务返回了 " + response.status + "，请检查课题目录。");
  }
  return format === "text" ? response.text() : response.json();
}

export const read = path => api(current() + "/" + path);
export const post = (path, body = {}) => api(current() + "/" + path, { ...body, stamp: page.model.stamp });
