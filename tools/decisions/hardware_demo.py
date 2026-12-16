import argparse
import asyncio
import json
import math
import signal
import time
import uuid
from contextlib import nullcontext
from pathlib import Path

from openai import AsyncOpenAI

from config.proto.config_pb2 import General
from ros2.proto import ros2_data_type_pb2
from ros2.utils.ros_python_paths import setup_import_paths
from tools.decisions.live_pan_tracking import LivePanBridge
from tools.decisions.pan_command import tracking_action
from tools.decisions.pan_tracking import load_tracking_config
from tools.decisions.ros_pan import RosPanMotor, subscribe_pan_inputs
from tools.decisions.sample_validation import require_same_clock, validate_sample
from tools.mcp.decisions_chat_router import DecisionsRequests
from tools.mcp.goal_chat import GoalChat


def local_receipt_clock():
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not boot:
        raise ValueError("Missing local boot clock")
    return "linux-monotonic:" + boot


def pan_endpoint(config, board_node):
    if config.general.operation_mode != General.MODE_TEST or config.HasField(
        "simulation"
    ):
        raise ValueError("Select a hardware tracking preset in MODE_TEST")
    (model,) = config.ai.models.single_models
    (question,) = model.decisions_config.policy.questions
    action = tracking_action(config, question.joint_name)
    (command,) = action.node.subscriptions
    if (
        not command.topic
        or command.ros2_data_type != ros2_data_type_pb2.FLOAT32
        or not action.actuator.sts3215_config.hold_position_on_enable
    ):
        raise ValueError("Expected an STS position command with hold on enable")
    if not board_node.startswith("/") or board_node.endswith("/"):
        raise ValueError("Supply the fully qualified board node name")
    return command.topic, f"{board_node}/{question.joint_name}"


async def connect_pan(node, config, board_node, stop):
    import rclpy

    clock = local_receipt_clock()
    endpoint = pan_endpoint(config, board_node)
    bridge = None
    samples = {}

    def receive(kind, packet):
        if bridge is None:
            validate_sample(packet, kind, kind)
            require_same_clock(clock, packet.sample_metadata.host_clock_id)
            samples[kind] = packet
        elif kind == "image":
            bridge.receive_frame(packet)
        else:
            bridge.position(packet)

    inputs = subscribe_pan_inputs(
        node, config, lambda p: receive("image", p), lambda p: receive("position", p)
    )

    camera, encoder = inputs
    motor = RosPanMotor(node, *endpoint, feedback_topic=encoder.topic_name)

    def ready():
        return motor.ready() and node.count_publishers(camera.topic_name) == 1

    age = (
        config.ai.models.single_models[0].decisions_config.max_receipt_age_ms
        * 1_000_000
    )
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        if stop.is_set():
            raise InterruptedError("Stopped during ROS discovery")
        rclpy.spin_once(node, timeout_sec=0)
        now = time.monotonic_ns()
        if (
            len(samples) == 2
            and all(
                p.sample_metadata.measurement_valid
                and 0 <= now - p.sample_metadata.host_receipt_steady_ns < age
                for p in samples.values()
            )
            and ready()
        ):
            frame = samples["image"].sample_metadata
            joint = samples["position"].sample_metadata
            trace = dict(
                run=uuid.uuid4().hex,
                start_ns=now,
                camera_source=frame.source_instance_id,
                joint_source=joint.source_instance_id,
                host_clock_id=clock,
            )
            bridge = LivePanBridge(config, trace, motor)
            bridge.position(samples["position"])
            samples.clear()
            return bridge, inputs, ready
        await asyncio.sleep(0.001)
    raise TimeoutError("Missing, stale or ambiguous camera, encoder or pan endpoint")


async def run_hardware(node, config, board_node, api, goal, duration, stop):
    import rclpy

    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Duration must be finite and positive")
    bridge, inputs, ready = await connect_pan(node, config, board_node, stop)
    goals = GoalChat(
        lambda: nullcontext(bridge), config, action_range_rad=bridge.action_range_rad
    )
    router = DecisionsRequests(api, None, goals=goals)
    turn = asyncio.create_task(router.request(goal, 1))
    deadline = time.monotonic() + duration
    try:
        while not stop.is_set() and time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0)
            if not ready():
                raise RuntimeError("Lost or ambiguous ROS endpoint")
            if turn.done():
                report = turn.result()
                if report["outcome"] != "completed":
                    raise RuntimeError(report["reply"])
                if goals.task is None or goals.task.done() or not bridge.goal:
                    break
            await asyncio.sleep(0.001)
    finally:
        try:
            goals.stop()
        finally:
            turn.cancel()
            for sub in inputs:
                node.destroy_subscription(sub)
            shutdown = asyncio.create_task(goals.close())
            while not shutdown.done():
                rclpy.spin_once(node, timeout_sec=0)
                await asyncio.sleep(0.001)
            await shutdown
            await asyncio.gather(turn, return_exceptions=True)
        if goals.task is not None and not goals.task.cancelled():
            goals.task.result()
    if turn.cancelled():
        raise TimeoutError("Demo ended before routing completed")
    return turn.result(), list(bridge.rows.values())


async def main(args):
    config = load_tracking_config(args.config)
    setup_import_paths()
    import rclpy
    from rclpy.signals import SignalHandlerOptions

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        loop.add_signal_handler(sig, stop.set)
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    try:
        node = rclpy.create_node("decisions_pan_demo")
        try:
            async with AsyncOpenAI(
                base_url="https://api.openai.com/v1", max_retries=0
            ) as api:
                report, rows = await run_hardware(
                    node,
                    config,
                    args.board_node,
                    api,
                    args.goal,
                    args.duration_seconds,
                    stop,
                )
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()
    for item in (report, *rows):
        print(json.dumps(item, allow_nan=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        allow_abbrev=False, description="Run one bounded physical camera-head goal."
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--board-node", required=True)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--duration-seconds", type=float, required=True)
    parser.add_argument("--enable-motion", action="store_true", required=True)
    asyncio.run(main(parser.parse_args()))
