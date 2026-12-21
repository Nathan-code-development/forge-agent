import { test } from "node:test";
import assert from "node:assert/strict";
import { createApp } from "../src/app.js";
import { NoteStore } from "../src/store.js";

async function withServer(fn) {
  const server = createApp(new NoteStore()).listen(0);
  await new Promise((r) => server.once("listening", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await fn(base);
  } finally {
    server.close();
  }
}

const post = (base, body) =>
  fetch(`${base}/notes`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

test("create and get", async () => {
  await withServer(async (base) => {
    const r = await post(base, { title: "Hello", tags: ["a"] });
    assert.equal(r.status, 201);
    const n = await r.json();
    const g = await (await fetch(`${base}/notes/${n.id}`)).json();
    assert.equal(g.title, "Hello");
  });
});

test("list returns array", async () => {
  await withServer(async (base) => {
    await post(base, { title: "A" });
    await post(base, { title: "B" });
    const list = await (await fetch(`${base}/notes`)).json();
    assert.ok(Array.isArray(list));
    assert.equal(list.length, 2);
  });
});

test("validation", async () => {
  await withServer(async (base) => {
    assert.equal((await post(base, { title: "" })).status, 400);
    assert.equal((await post(base, { title: "x", tags: [1] })).status, 400);
  });
});
