import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import notes_service as ns  # noqa: E402


class Basic(unittest.TestCase):
    def setUp(self):
        ns.reset()

    def test_create_list_get(self):
        n = ns.create_note("alice", "photosynthesis basics", "bio")
        self.assertEqual([x["id"] for x in ns.list_notes("alice")], [n["id"]])
        self.assertEqual(ns.get_note("alice", n["id"])["text"], "photosynthesis basics")

    def test_update_delete(self):
        n = ns.create_note("alice", "draft")
        ns.update_note("alice", n["id"], "final")
        self.assertEqual(ns.get_note("alice", n["id"])["text"], "final")
        ns.delete_note("alice", n["id"])
        with self.assertRaises(ns.NotFound):
            ns.get_note("alice", n["id"])

    def test_search_and_assistant(self):
        ns.create_note("alice", "Krebs cycle notes")
        self.assertEqual(len(ns.search("alice", "krebs")), 1)
        r = ns.ask_assistant("alice", {"message": "summarise"})
        self.assertEqual(r["context"], ["Krebs cycle notes"])


if __name__ == "__main__":
    unittest.main()
