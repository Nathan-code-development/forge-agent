// HTTP 层：只用 node:http。
import { createServer } from "node:http";
import { NoteStore } from "./store.js";

function send(res, status, data) {
  const body = data === undefined ? "" : JSON.stringify(data);
  res.writeHead(status, { "content-type": "application/json; charset=utf-8" });
  res.end(body);
}

async function readJson(req) {
  let raw = "";
  for await (const chunk of req) raw += chunk;
  if (!raw) return {};
  return JSON.parse(raw);
}

function validateNew(input) {
  if (typeof input.title !== "string" || input.title.trim() === "") return "title 必填";
  if (input.title.length > 120) return "title 不能超过 120 个字符";
  if (input.body !== undefined && typeof input.body !== "string") return "body 必须是字符串";
  if (input.tags !== undefined && !(Array.isArray(input.tags) && input.tags.every((t) => typeof t === "string")))
    return "tags 必须是字符串数组";
  return null;
}

export function createApp(store = new NoteStore()) {
  return createServer(async (req, res) => {
    const url = new URL(req.url, "http://localhost");
    const parts = url.pathname.split("/").filter(Boolean);
    try {
      if (parts[0] !== "notes") return send(res, 404, { error: "not found" });
      const id = parts[1];

      if (req.method === "GET" && !id) return send(res, 200, store.list());

      if (req.method === "POST" && !id) {
        const input = await readJson(req);
        const err = validateNew(input);
        if (err) return send(res, 400, { error: err });
        return send(res, 201, store.create(input));
      }

      if (id && req.method === "GET") {
        const n = store.get(id);
        return n ? send(res, 200, n) : send(res, 404, { error: "not found" });
      }

      if (id && req.method === "DELETE") {
        return store.remove(id) ? send(res, 204) : send(res, 404, { error: "not found" });
      }

      return send(res, 405, { error: "method not allowed" });
    } catch (e) {
      if (e instanceof SyntaxError) return send(res, 400, { error: "请求体不是合法 JSON" });
      return send(res, 500, { error: "internal error" });
    }
  });
}
