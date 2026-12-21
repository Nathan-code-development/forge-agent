import { test } from "node:test";
import assert from "node:assert/strict";
import { withServer, seed, get } from "./_helpers.js";

test("默认 limit=20、offset=0，total 是分页前总数", async () => {
  await withServer(async (base) => {
    await seed(base, 25, (i) => ({ title: `n${i}`, tags: i % 2 ? ["odd"] : ["even"] }));
    const r = await get(base, "/notes?offset=0");
    assert.equal(r.status, 200);
    assert.equal(r.body.limit, 20);
    assert.equal(r.body.offset, 0);
    assert.equal(r.body.total, 25);
    assert.equal(r.body.items.length, 20);
    assert.equal(r.body.items[0].title, "n0");
  });
});

test("limit + offset 翻页，筛选后再分页", async () => {
  await withServer(async (base) => {
    await seed(base, 25, (i) => ({ title: `n${i}`, tags: i % 2 ? ["odd"] : ["even"] }));
    const r = await get(base, "/notes?tag=odd&limit=5&offset=5");
    assert.equal(r.body.total, 12);
    assert.deepEqual(r.body.items.map((n) => n.title), ["n11", "n13", "n15", "n17", "n19"]);
    const tail = await get(base, "/notes?limit=10&offset=20");
    assert.equal(tail.body.items.length, 5);
    const past = await get(base, "/notes?offset=100");
    assert.equal(past.status, 200);
    assert.deepEqual(past.body.items, []);
    assert.equal(past.body.total, 25);
  });
});

test("limit 超过 100 按 100 处理", async () => {
  await withServer(async (base) => {
    await seed(base, 3, (i) => ({ title: `n${i}` }));
    const r = await get(base, "/notes?limit=500");
    assert.equal(r.status, 200);
    assert.equal(r.body.limit, 100);
    assert.equal(r.body.items.length, 3);
  });
});
