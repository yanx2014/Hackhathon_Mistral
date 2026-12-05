"""Part C: stored Assistant conversations (local SQLite)."""
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.dashboard.chat_store import ChatStore, group_label, make_title  # noqa: E402


class ChatStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ChatStore(Path(self.tmp.name) / "chats.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_starts_empty(self):
        self.assertEqual(self.store.list(), [])

    def test_create_append_and_read_back(self):
        cid = self.store.create("What's the   worker\nspend?")
        self.store.append(cid, {"role": "user", "content": "What's the worker spend?"})
        self.store.append(cid, {"role": "assistant", "content": "Unavailable.",
                                "sources": [{"label": "worker metrics", "source": "LIVE"}]})
        self.store.append(cid, {"role": "assistant", "content": "Boom", "error": True})
        self.assertEqual(self.store.get(cid)["title"], "What's the worker spend?")
        self.assertEqual(self.store.messages(cid), [
            {"role": "user", "content": "What's the worker spend?"},
            {"role": "assistant", "content": "Unavailable.",
             "sources": [{"label": "worker metrics", "source": "LIVE"}]},
            {"role": "assistant", "content": "Boom", "error": True},
        ])

    def test_list_is_most_recent_activity_first(self):
        a = self.store.create("first")
        time.sleep(0.002)
        b = self.store.create("second")
        self.assertEqual([c["id"] for c in self.store.list()], [b, a])
        time.sleep(0.002)
        self.store.append(a, {"role": "user", "content": "follow-up"})
        self.assertEqual([c["id"] for c in self.store.list()], [a, b])

    def test_rename(self):
        cid = self.store.create("old")
        self.store.rename(cid, "  Budget   questions ")
        self.assertEqual(self.store.get(cid)["title"], "Budget questions")

    def test_delete_cascades_to_messages(self):
        cid = self.store.create("bye")
        self.store.append(cid, {"role": "user", "content": "bye"})
        self.store.delete(cid)
        self.assertIsNone(self.store.get(cid))
        self.assertEqual(self.store.messages(cid), [])
        self.assertEqual(self.store.list(), [])

    def test_survives_reopening_the_file(self):
        cid = self.store.create("persist me")
        self.store.append(cid, {"role": "user", "content": "persist me"})
        again = ChatStore(self.store.path)
        self.assertEqual(again.messages(cid), [{"role": "user", "content": "persist me"}])


class HelpersTest(unittest.TestCase):
    def test_title_is_single_line_and_short(self):
        self.assertEqual(make_title(""), "New conversation")
        long = make_title("word " * 40)
        self.assertLessEqual(len(long), 48)
        self.assertTrue(long.endswith("…"))

    def test_group_labels(self):
        now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
        self.assertEqual(group_label(now, now), "Today")
        self.assertEqual(group_label(now - timedelta(days=1), now), "Yesterday")
        self.assertEqual(group_label(now - timedelta(days=3), now), "Previous 7 days")
        self.assertEqual(group_label(now - timedelta(days=30), now), "Older")


if __name__ == "__main__":
    unittest.main()
