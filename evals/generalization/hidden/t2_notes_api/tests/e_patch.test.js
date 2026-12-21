import { test } from "node:test";
import assert from "node:assert/strict";
import { withServer, post, patch, get, sleep } from "./_helpers.js";

test("PATCH 只改传了的字段，updatedAt 更新、createdAt 不变", async () => {
  await withServer(async (base) => {
    const n = await (await post(base, { title: "old", body: "keep me", tags: ["a"] })).json();
    await sleep(15);
    const r = await patch(base, n.id, { title: "new" });
    assert.equal(r.status, 200);
    const u = await r.json();
    assert.equal(u.title, "new");
    assert.equal(u.body, "keep me");
    assert.deepEqual(u.tags, ["a"]);
    assert.equal(u.createdAt, n.createdAt);
    assert.ok(u.updatedAt > n.updatedAt, "updatedAt 应该更新");
    assert.equal((await get(base, `/notes/${n.id}`)).body.title, "new");
    const r2 = await patch(base, n.id, { tags: ["x", "y"], body: "" });
    const u2 = await r2.json();
    assert.deepEqual(u2.tags, ["x", "y"]);
    assert.equal(u2.body, "");
    assert.equal(u2.title, "new");
  });
});

test("PATCH 校验", async () => {
  await withServer(async (base) => {
    const n = await (await post(base, { title: "t" })).json();
    for (const body of [{ title: "" }, { title: "  " }, { title: "x".repeat(121) }, { tags: [1] }, { tags: "a" },
      { body: 3 }, { title: "ok", color: "red" }]) {
      const r = await patch(base, n.id, body);
      assert.equal(r.status, 400, JSON.stringify(body));
      assert.equal(typeof (await r.json()).error, "string");
    }
    assert.equal((await get(base, `/notes/${n.id}`)).body.title, "t", "校验失败时不能改动数据");
    const bad = await patch(base, n.id, "{not json", true);
    assert.equal(bad.status, 400);
    const missing = await patch(base, "no-such-id", { title: "x" });
    assert.equal(missing.status, 404);
  });
});
