from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from harness.commands import apply_command
from harness.runtime import AgentRuntime
from tests.test_agent import FakeClient, _message, _settings


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.runtime = AgentRuntime(_settings(self.root), client=FakeClient([_message("好")]))
        self.session = self.runtime.open_session("window-1")
        self.session.append({"role": "user", "content": "杭州天气怎么样"})
        self.runtime.store.save(self.session)

    def test_think_command_changes_reasoning_effort(self) -> None:
        shown = apply_command(self.runtime, self.session, "/think")
        self.assertIn("high", shown.message)
        changed = apply_command(self.runtime, self.session, "/think low")
        self.assertEqual(self.runtime.settings.reasoning_effort, "low")
        self.assertIn("low", changed.message)
        rejected = apply_command(self.runtime, self.session, "/think turbo")
        self.assertIn("只能是", rejected.message)
        self.assertEqual(self.runtime.settings.reasoning_effort, "low")

    def test_new_and_resume_history(self) -> None:
        created = apply_command(self.runtime, self.session, "/new")
        self.assertTrue(created.switched)
        self.assertIsNotNone(created.session)
        self.assertNotEqual(created.session.session_id, "window-1")

        opened = apply_command(self.runtime, created.session, "/resume")
        self.assertTrue(opened.open_history)
        self.assertFalse(opened.switched)
        removed = apply_command(self.runtime, created.session, "/history")
        self.assertIn("未知命令", removed.message)

        resumed = apply_command(self.runtime, created.session, "/resume window-1")
        self.assertTrue(resumed.switched)
        self.assertEqual(resumed.session.session_id, "window-1")
        self.assertEqual(resumed.session.history[0]["content"], "杭州天气怎么样")

        summaries = self.runtime.store.list_summaries()
        index = next(i for i, item in enumerate(summaries, start=1) if item["session_id"] == "window-1")
        by_index = apply_command(self.runtime, created.session, f"/resume {index}")
        self.assertTrue(by_index.switched)
        self.assertEqual(by_index.session.session_id, "window-1")
        self.assertEqual(by_index.session.history[0]["content"], "杭州天气怎么样")

    def test_resume_unknown_history_does_not_create_a_session(self) -> None:
        missing = apply_command(self.runtime, self.session, "/resume missing-window")
        self.assertFalse(missing.switched)
        self.assertIn("找不到", missing.message)
        self.assertNotIn("missing-window", self.runtime.store.list_ids())


if __name__ == "__main__":
    unittest.main()
