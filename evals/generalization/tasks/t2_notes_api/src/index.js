import { createApp } from "./app.js";
import { NoteStore } from "./store.js";

const port = Number(process.env.PORT || 3000);
createApp(new NoteStore(process.env.NOTES_FILE || null)).listen(port, () => {
  console.log(`notes-api listening on http://localhost:${port}`);
});
