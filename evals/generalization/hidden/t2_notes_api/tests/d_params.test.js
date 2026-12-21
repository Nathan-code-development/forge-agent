import { test } from "node:test";
import assert from "node:assert/strict";
import { withServer, seed, get } from "./_helpers.js";

test("非法的 limit / offset 返回 400 和 error", async () => {
  await withServer(async (base) => {
    await seed(base, 2, (i) => ({ title: `n${i}` }));
    for (const qs of ["limit=0", "limit=-1", "limit=abc", "limit=2.5", "offset=-2", "offset=1.5", "offset=x", "limit="]) {
      const r = await get(base, `/notes?${qs}`);
      assert.equal(r.status, 400, qs);
      assert.equal(typeof r.body.error, "string", qs);
    }
  });
});
