import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { NoteStore } from "../src/store.js";
import { withServer, post, patch } from "./_helpers.js";

test("修改会落盘：重启后仍在", async () => {
  const file = join(mkdtempSync(join(tmpdir(), "notes-")), "notes.json");
  let id;
  await withServer(async (base) => {
    id = (await (await post(base, { title: "before", body: "b" })).json()).id;
    assert.equal((await patch(base, id, { title: "after" })).status, 200);
  }, new NoteStore(file));
  const reopened = new NoteStore(file);
  assert.equal(reopened.get(id).title, "after");
  assert.equal(reopened.get(id).body, "b");
});
