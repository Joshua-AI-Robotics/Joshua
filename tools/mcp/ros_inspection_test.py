import asyncio
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.mcp.config_validation_server import ValidationService


class RosInspectionContractTest(unittest.TestCase):
    def test_native_topic_inspection_is_available(self):
        self.assertIsNotNone(
            importlib.util.find_spec("tools.mcp.ros_inspection"),
            "The shared native ROS topic inspector is missing",
        )


class RosInspectionBehaviorTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tools.mcp.ros_inspection import RosInspector

        self.temp = tempfile.TemporaryDirectory()
        self.helper = Path(self.temp.name, "helper")
        self.helper.write_text("#!/usr/bin/python3\nimport time\ntime.sleep(60)\n")
        self.helper.chmod(0o700)
        self.service = ValidationService(self.temp.name, str(self.helper), timeout=0.2)
        self.inspector = RosInspector(self.service, str(self.helper))

    async def asyncTearDown(self):
        await self.service.close()
        self.temp.cleanup()

    async def test_invalid_arguments_never_start_helper(self):
        for name, args in (
            ("list_ros_topics", {"command": "anything"}),
            ("get_ros_topic_info", {"topic": "/bad topic"}),
            ("get_ros_topic_info", {"topic": "relative"}),
            ("read_ros_topic_once", {"topic": "/topic", "timeout_seconds": True}),
            ("read_ros_topic_once", {"topic": "/topic", "timeout_seconds": 6}),
            (
                "read_ros_topic_once",
                {"topic": "/topic", "timeout_seconds": float("nan")},
            ),
            ("read_ros_topic_once", {"topic": "/topic", "executable": "x"}),
        ):
            with self.subTest(name=name, args=args):
                report = await self.inspector.query(name, args)
                self.assertEqual(report["status_code"], "INVALID_ARGUMENT")
                self.assertFalse(self.service._busy)

    async def test_timeout_and_busy_are_bounded(self):
        pending = asyncio.create_task(self.inspector.query("list_ros_topics", {}))
        while not self.service._busy:
            await asyncio.sleep(0)
        busy = await self.inspector.query("list_ros_topics", {})
        self.assertEqual(busy["status_code"], "RESOURCE_EXHAUSTED")
        report = await pending
        self.assertEqual(report["status_code"], "DEADLINE_EXCEEDED")
        self.assertFalse(self.service._busy)

    async def test_cancel_reaps_helper_and_allows_reuse(self):
        pidfile = Path(self.temp.name, "pid")
        self.helper.write_text(
            "#!/usr/bin/python3\nimport os,time,pathlib\n"
            f"pathlib.Path({str(pidfile)!r}).write_text(str(os.getpid()))\n"
            "time.sleep(60)\n"
        )
        task = asyncio.create_task(self.inspector.query("list_ros_topics", {}))
        for _ in range(100):
            if pidfile.exists():
                break
            await asyncio.sleep(0.01)
        self.assertTrue(pidfile.exists())
        pid = int(pidfile.read_text())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertFalse(self.service._busy)

    async def test_oversized_or_malformed_report_is_not_success(self):
        for content, status in (
            ("x" * 65537, "RESOURCE_EXHAUSTED"),
            ("{}", "DATA_LOSS"),
        ):
            self.helper.write_text("#!/usr/bin/python3\nprint(" + repr(content) + ")\n")
            report = await self.inspector.query("list_ros_topics", {})
            self.assertEqual(report["status_code"], status)

    async def test_helper_uses_pinned_domain_and_fixed_arguments(self):
        from tools.mcp.ros_inspection import ros_report

        report = ros_report(
            "get_ros_topic_info", "OK", domain_id=self.inspector.domain_id
        )
        self.helper.write_text(
            "#!/usr/bin/python3\nimport sys\n"
            "assert sys.argv[1:3] == ['--operation', 'get_ros_topic_info']\n"
            f"assert sys.argv[3:5] == ['--domain-id', '{self.inspector.domain_id}']\n"
            "assert sys.argv[-2:] == ['--topic', '/example']\n"
            f"print({json.dumps(report)!r})\n"
        )
        result = await self.inspector.query("get_ros_topic_info", {"topic": "/example"})
        self.assertEqual(result["status_code"], "OK")

    async def test_closed_server_refuses_new_ros_calls(self):
        await self.service.close()
        result = await self.inspector.query("list_ros_topics", {})
        self.assertEqual(result["status_code"], "UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
