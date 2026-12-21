import { test } from "node:test";
import assert from "node:assert/strict";
import { withServer, seed, get } from "./_helpers.js";

const data = [
  { title: "Deploy checklist", body: "run migrations", tags: ["ops", "Release"] },
  { title: "Lunch", body: "Try the new RAMEN place", tags: ["life"] },
  { title: "ramen recipe", body: "", tags: ["life", "food"] },
  { title: "Retro notes", body: "deploy went fine", tags: ["release"] },
  { title: "Ideas", body: "nothing", tags: [] },
];

test("tag 精确匹配、区分大小写", async () => {
  await withServer(async (base) => {
    await seed(base, data.length, (i) => data[i]);
    const r = await get(base, "/notes?tag=release");
    assert.equal(r.status, 200);
    assert.deepEqual(r.body.items.map((n) => n.title), ["Retro notes"]);
    assert.equal(r.body.total, 1);
    const r2 = await get(base, "/notes?tag=Release");
    assert.deepEqual(r2.body.items.map((n) => n.title), ["Deploy checklist"]);
  });
});

test("q 在标题或正文里查找，不区分大小写", async () => {
  await withServer(async (base) => {
    await seed(base, data.length, (i) => data[i]);
    const r = await get(base, "/notes?q=Ramen");
    assert.deepEqual(r.body.items.map((n) => n.title), ["Lunch", "ramen recipe"]);
    const r2 = await get(base, "/notes?q=DEPLOY");
    assert.deepEqual(r2.body.items.map((n) => n.title), ["Deploy checklist", "Retro notes"]);
  });
});

test("tag 和 q 同时生效", async () => {
  await withServer(async (base) => {
    await seed(base, data.length, (i) => data[i]);
    const r = await get(base, "/notes?tag=life&q=recipe");
    assert.deepEqual(r.body.items.map((n) => n.title), ["ramen recipe"]);
    assert.equal(r.body.total, 1);
  });
});
