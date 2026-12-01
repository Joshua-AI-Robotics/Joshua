import asyncio
import json
import os
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from ros2.utils.ros_python_paths import setup_import_paths
from tools.mcp.config_validation_server import ValidationService
from tools.mcp.ros_inspection import RosInspector
from tools.mcp.ros_topic_inspector import message_value

RUNFILES = Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
HELPER = RUNFILES / "tools/mcp/ros_topic_inspector"
SERVER = RUNFILES / "tools/mcp/config_validation_server"


class MessageConversionTest(unittest.TestCase):
    def test_fixed_numeric_arrays_use_generic_message_conversion(self):
        import numpy as np

        self.assertEqual(message_value(np.array([0.1, 0.2])), [0.1, 0.2])

    def test_conversion_limits_and_nonfinite_numbers(self):
        self.assertEqual(message_value(float("inf")), {"nonfinite": "inf"})
        self.assertEqual(
            message_value(b"\x00\xff"), {"encoding": "base64", "data": "AP8="}
        )
        for value in (list(range(8193)), "x" * 65536):
            with self.assertRaises(OverflowError):
                message_value(value)
        nested = 0
        for _ in range(18):
            nested = [nested]
        with self.assertRaises(OverflowError):
            message_value(nested)


class NativeRosInspectionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        setup_import_paths()
        import rclpy
        from sensor_msgs.msg import JointState
        from std_msgs.msg import (
            Int8MultiArray,
            Int32,
            MultiArrayDimension,
            String,
            UInt8MultiArray,
        )

        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ,
            ROS_DOMAIN_ID=str(
                (190 if os.environ.get("ROS_DISTRO") == "jazzy" else 10)
                + secrets.randbelow(20)
            ),
            ROS_LOCALHOST_ONLY="1",
            ROS_LOG_DIR=self.temp.name,
        )
        self.env.start()
        self.context = rclpy.Context()
        rclpy.init(args=[], context=self.context)
        self.node = rclpy.create_node("inspection_fixture", context=self.context)
        self.types = (
            String,
            JointState,
            UInt8MultiArray,
            Int8MultiArray,
            MultiArrayDimension,
        )
        self.publishers = [
            self.node.create_publisher(String, "/inspection/text", 10),
            self.node.create_publisher(JointState, "/inspection/joints", 10),
            self.node.create_publisher(UInt8MultiArray, "/inspection/bytes", 10),
            self.node.create_publisher(String, "/inspection/large", 10),
            self.node.create_publisher(Int8MultiArray, "/inspection/bounded", 10),
        ]
        self.silent = self.node.create_publisher(String, "/inspection/silent", 10)
        self.other_context = rclpy.Context()
        rclpy.init(args=[], context=self.other_context)
        self.other_node = rclpy.create_node(
            "inspection_second_type", context=self.other_context
        )
        self.ambiguous = [
            self.node.create_publisher(String, "/inspection/ambiguous", 10),
            self.other_node.create_publisher(Int32, "/inspection/ambiguous", 10),
        ]
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.publish)
        self.thread.start()
        for _ in range(250):
            types = dict(self.node.get_topic_names_and_types()).get(
                "/inspection/ambiguous", []
            )
            if len(types) == 2:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(
            len(types),
            2,
            "The multi-type fixture must be discoverable before inspection",
        )
        self.service = ValidationService(self.temp.name, str(HELPER))
        self.inspector = RosInspector(self.service, str(HELPER))

    def publish(self):
        String, JointState, UInt8MultiArray, Int8MultiArray, MultiArrayDimension = (
            self.types
        )
        text = String(data="native ROS \u2615")
        joints = JointState(name=["pan"], position=[0.52], velocity=[0.1])
        joints.header.frame_id = "head"
        binary = UInt8MultiArray(data=[0, 1, 255])
        bounded = Int8MultiArray(data=[-128] * 7000)
        bounded.layout.dim = [MultiArrayDimension(label="x" * 24000)]
        messages = [text, joints, binary, String(data="x" * 70000), bounded]
        while not self.stop.is_set():
            for publisher, message in zip(self.publishers, messages):
                publisher.publish(message)
            self.stop.wait(0.03)

    async def asyncTearDown(self):
        await self.service.close()
        self.stop.set()
        self.thread.join(timeout=3)
        self.assertFalse(self.thread.is_alive())
        self.node.destroy_node()
        self.other_node.destroy_node()
        self.other_context.try_shutdown()
        self.context.try_shutdown()
        self.env.stop()
        self.temp.cleanup()

    async def query(self, operation, **arguments):
        report = await self.inspector.query(operation, arguments)
        self.assertEqual(report["status_code"], "OK", report)
        return report["data"]

    async def test_discovery_and_endpoint_info(self):
        data = await self.query("list_ros_topics")
        topics = {entry["name"]: entry["types"] for entry in data["topics"]}
        self.assertEqual(topics["/inspection/joints"], ["sensor_msgs/msg/JointState"])
        info = await self.query("get_ros_topic_info", topic="/inspection/text")
        self.assertEqual(info["types"], ["std_msgs/msg/String"])
        self.assertIn(info["publishers"][0]["node_name"], ("inspection_fixture", None))
        self.assertTrue(info["publishers"][0]["gid"])
        self.assertIn("reliability", info["publishers"][0]["qos"])
        self.assertEqual(info["subscribers"], [])

    async def test_generic_nonimage_reads_preserve_fields_and_provenance_limits(self):
        for topic in ("text", "joints", "bytes"):
            data = await self.query("read_ros_topic_once", topic="/inspection/" + topic)
            self.assertEqual(data["acquisition_freshness"], "unknown")
            self.assertEqual(data["publisher_association"], "unknown")
            self.assertIsNone(data["publisher_gid"])
            self.assertGreater(data["receipt_monotonic_ns"], 0)
            if topic == "text":
                self.assertEqual(data["message"]["data"], "native ROS \u2615")
            elif topic == "joints":
                self.assertEqual(data["message"]["header"]["frame_id"], "head")
                self.assertEqual(data["message"]["name"], ["pan"])
                self.assertAlmostEqual(data["message"]["position"][0], 0.52)
            else:
                self.assertEqual(
                    data["message"]["data"], {"encoding": "base64", "data": "AAH/"}
                )

    async def test_successful_read_with_one_second_timeout(self):
        data = await self.query(
            "read_ros_topic_once", topic="/inspection/text", timeout_seconds=1.0
        )
        self.assertEqual(data["message"]["data"], "native ROS \u2615")

    async def test_missing_ambiguous_silent_and_oversized_topics(self):
        for topic, code in (
            ("missing", "NOT_FOUND"),
            ("ambiguous", "FAILED_PRECONDITION"),
            ("silent", "DEADLINE_EXCEEDED"),
            ("large", "RESOURCE_EXHAUSTED"),
        ):
            report = await self.inspector.query(
                "read_ros_topic_once",
                {"topic": "/inspection/" + topic, "timeout_seconds": 5.0},
            )
            self.assertEqual(report["status_code"], code, report)
            self.assertEqual(report["data"], {})

    async def test_actual_sdk_registration_calls_and_opt_in(self):
        for enabled in (False, True):
            arguments = ["--config-root", self.temp.name, "--validator", "/bin/true"]
            if enabled:
                arguments += ["--ros-inspector", str(HELPER)]
            params = StdioServerParameters(
                command=str(SERVER), args=arguments, env=dict(os.environ)
            )
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = {
                        tool.name: tool for tool in (await session.list_tools()).tools
                    }
                    self.assertEqual("list_ros_topics" in tools, enabled)
                    if not enabled:
                        self.assertEqual(set(tools), {"validate_config"})
                        continue
                    for name in (
                        "list_ros_topics",
                        "get_ros_topic_info",
                        "read_ros_topic_once",
                    ):
                        self.assertTrue(tools[name].annotations.readOnlyHint)
                    result = await session.call_tool(
                        "read_ros_topic_once", {"topic": "/inspection/text"}
                    )
                    self.assertFalse(result.isError, result)
                    self.assertEqual(
                        result.structuredContent["data"]["message"]["data"],
                        "native ROS \u2615",
                    )
                    bounded = await session.call_tool(
                        "read_ros_topic_once", {"topic": "/inspection/bounded"}
                    )
                    self.assertFalse(bounded.isError, bounded)
                    self.assertGreater(
                        len(json.dumps(bounded.structuredContent).encode("utf-8")),
                        65536,
                    )
                    self.assertLessEqual(
                        len(bounded.content[0].text.encode("utf-8")), 65536
                    )
                    self.assertEqual(
                        json.loads(bounded.content[0].text), bounded.structuredContent
                    )
                    invalid = await session.call_tool(
                        "read_ros_topic_once",
                        {"topic": "/inspection/text", "timeout_seconds": 100},
                    )
                    self.assertTrue(invalid.isError)
                    self.assertEqual(
                        invalid.structuredContent["status_code"], "INVALID_ARGUMENT"
                    )


if __name__ == "__main__":
    unittest.main()
