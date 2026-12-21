import { createApp } from "../src/app.js";
import { NoteStore } from "../src/store.js";

export async function withServer(fn, store = new NoteStore()) {
  const server = createApp(store).listen(0);
  await new Promise((r) => server.once("listening", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await fn(base, store);
  } finally {
    await new Promise((r) => server.close(r));
  }
}
export const post = (base, body) =>
  fetch(`${base}/notes`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
export const patch = (base, id, body, raw = false) =>
  fetch(`${base}/notes/${id}`, { method: "PATCH", headers: { "content-type": "application/json" },
    body: raw ? body : JSON.stringify(body) });
export const get = async (base, path) => {
  const r = await fetch(base + path);
  return { status: r.status, body: r.status === 204 ? null : await r.json() };
};
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function seed(base, n, make) {
  const out = [];
  for (let i = 0; i < n; i++) {
    out.push(await (await post(base, make(i))).json());
    await sleep(2);
  }
  return out;
}
