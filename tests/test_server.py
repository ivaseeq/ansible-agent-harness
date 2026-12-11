import asyncio
import threading
import unittest
from unittest.mock import patch

from ansible_agent_harness import server


class CancellationTest(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_caller_cannot_overlap_its_running_lab(self):
        started = threading.Event()
        finish = threading.Event()

        def running(*args):
            started.set()
            finish.wait(timeout=5)
            return {"status": "passed"}

        with patch.object(server, "dispatch", side_effect=running) as dispatch:
            with patch.dict("os.environ", HARNESS_IMAGE_ID="sha256:" + "a" * 64):
                task = asyncio.create_task(server.call_tool("test_playbook", {}))
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 2))
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                    second = await server.call_tool("test_playbook", {})
                    self.assertEqual(second.structuredContent["errors"], [{"code": "lab_busy"}])
                    self.assertEqual(dispatch.call_count, 1)
                finally:
                    finish.set()
                    # Дождаться выхода рабочего потока и освобождения его блокировки.
                    if await asyncio.to_thread(server.busy.acquire, timeout=2):
                        server.busy.release()
                third = await server.call_tool("test_playbook", {})
                self.assertEqual(third.structuredContent["status"], "passed")
