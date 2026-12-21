// 笔记存储：内存 + 可选落盘（JSON 文件）。
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { randomUUID } from "node:crypto";

export class NoteStore {
  constructor(file = null) {
    this.file = file;
    this.notes = new Map();
    if (file && existsSync(file)) {
      for (const n of JSON.parse(readFileSync(file, "utf8"))) this.notes.set(n.id, n);
    }
  }

  #save() {
    if (this.file) writeFileSync(this.file, JSON.stringify([...this.notes.values()], null, 2));
  }

  list() {
    return [...this.notes.values()].sort((a, b) => a.createdAt.localeCompare(b.createdAt));
  }

  get(id) {
    return this.notes.get(id) ?? null;
  }

  create({ title, body = "", tags = [] }) {
    const now = new Date().toISOString();
    const note = { id: randomUUID(), title, body, tags, createdAt: now, updatedAt: now };
    this.notes.set(note.id, note);
    this.#save();
    return note;
  }

  remove(id) {
    const ok = this.notes.delete(id);
    if (ok) this.#save();
    return ok;
  }
}
