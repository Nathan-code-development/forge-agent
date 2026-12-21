import { test } from "node:test";
import assert from "node:assert/strict";
import { withServer, seed, get, post } from "./_helpers.js";

test("无参数 GET /notes 仍返回按 createdAt 升序的数组", async () => {
  await withServer(async (base) => {
    await seed(base, 25, (i) => ({ title: `n${i}` }));
    const r = await get(base, "/notes");
    assert.equal(r.status, 200);
    assert.ok(Array.isArray(r.body));
    assert.equal(r.body.length, 25);
    assert.deepEqual(r.body.map((n) => n.title), Array.from({ length: 25 }, (_, i) => `n${i}`));
  });
});

test("原有接口不受影响", async () => {
  await withServer(async (base) => {
    assert.equal((await post(base, { title: "" })).status, 400);
    assert.equal((await post(base, { title: "x".repeat(121) })).status, 400);
    const n = await (await post(base, { title: "keep", body: "b", tags: ["t"] })).json();
    assert.equal((await get(base, `/notes/${n.id}`)).body.title, "keep");
    assert.equal((await fetch(`${base}/notes/${n.id}`, { method: "DELETE" })).status, 204);
    assert.equal((await fetch(`${base}/notes/${n.id}`, { method: "DELETE" })).status, 404);
    assert.equal((await get(base, "/nope")).status, 404);
  });
});
