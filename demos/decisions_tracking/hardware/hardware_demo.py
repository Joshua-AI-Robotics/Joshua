import argparse
import asyncio
import copy
import json
import math
import os
import queue
import signal
import sys
import threading
import time
import uuid
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from dataclasses import asdict, replace
from pathlib import Path

from aiohttp import web
from openai import AsyncOpenAI

from config.proto.config_pb2 import General
from demos.decisions_tracking.goal_chat import GoalChat
from demos.decisions_tracking.hardware.live_pan_tracking import LivePanBridge
from demos.decisions_tracking.hardware.pan_command import tracking_action
from demos.decisions_tracking.hardware.ros_pan import RosPanMotor, pan_inputs
from demos.decisions_tracking.pan_tracking import load_tracking_config
from demos.decisions_tracking.sample_validation import (
    local_receipt_clock,
    require_same_clock,
    validate_sample,
)
from demos.decisions_tracking.ui.pan_panel import panel
from ros2.proto import ros2_data_type_pb2
from ros2.utils.ros_python_paths import setup_import_paths
from tools.mcp.decisions_chat_router import DecisionsRequests


def pan_endpoint(config, board_node):
    if config.general.operation_mode != General.MODE_TEST or config.HasField(
        "simulation"
    ):
        raise ValueError("Select a hardware tracking preset in MODE_TEST")
    (model,) = config.ai.models.single_models
    (question,) = model.openai_decisions_config.policy.questions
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


async def connect_pan(node, config, board_node, stop, resources, cli_args=None):
    import rclpy

    from ai.inference.host import InferenceHost, subscribe_packets

    if isinstance(node, InferenceHost):
        raise ValueError(
            "InferenceHost already owns its bindings. Pass None for a new pan host."
        )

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

    bindings = pan_inputs(
        config, lambda p: receive("image", p), lambda p: receive("position", p)
    )
    (model,) = config.ai.models.single_models
    if node is None:
        node = InferenceHost(
            "decisions_pan_demo",
            model.node.id,
            config,
            choice_inputs=bindings,
            cli_args=cli_args,
        )
        resources.callback(node.destroy_node)
        resources.callback(node.shutdown)
        inputs = node.packet_subscriptions
        runtime = node.runtime
    else:
        inputs = subscribe_packets(node, model, bindings)
        runtime = None
    subscriptions = resources.enter_context(ExitStack())
    for sub in inputs:
        subscriptions.callback(node.destroy_subscription, sub)

    camera, encoder = inputs
    motor = RosPanMotor(node, *endpoint, feedback_topic=encoder.topic_name)
    resources.callback(motor.close)

    def ready():
        return motor.ready() and node.count_publishers(camera.topic_name) == 1

    age = model.openai_decisions_config.max_receipt_age_ms * 1_000_000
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
            bridge = LivePanBridge(
                config, trace, motor, stopping=stop.is_set, runtime=runtime
            )
            bridge.position(samples["position"])
            samples.clear()
            return node, bridge, subscriptions, ready
        await asyncio.sleep(0.001)
    raise TimeoutError("Missing, stale or ambiguous camera, encoder or pan endpoint")


def bind_thresholds(node, bridge, *, resources=None):
    from rcl_interfaces.msg import ParameterDescriptor, SetParametersResult

    initial = bridge.thresholds
    check_settings = False
    descriptions = {
        "min_confidence": "Minimum action confidence in [0, 1]",
        "max_displacement_rad": "Maximum absolute pan change since capture in radians",
    }
    for name, value in asdict(initial).items():
        node.declare_parameter(
            name,
            value,
            ParameterDescriptor(description=descriptions[name]),
            ignore_override=True,
        )
        if resources is not None:
            resources.callback(node.undeclare_parameter, name)

    def validate(parameters):
        nonlocal check_settings
        updates = {}
        for param in parameters:
            if param.name in descriptions:
                if param.name in updates:
                    return SetParametersResult(
                        successful=False, reason="Duplicate threshold"
                    )
                updates[param.name] = param.value
        try:
            replace(initial, **updates)
        except ValueError as error:
            return SetParametersResult(successful=False, reason=str(error))
        if updates:
            check_settings = True
        return SetParametersResult(successful=True)

    node.add_on_set_parameters_callback(validate)
    if resources is not None:
        resources.callback(node.remove_on_set_parameters_callback, validate)

    def refresh():
        nonlocal check_settings
        if not check_settings:
            return
        check_settings = False
        values = {p.name: p.value for p in node.get_parameters(list(descriptions))}
        bridge.set_thresholds(replace(initial, **values))

    return refresh


@contextmanager
def progress_output(fd):
    lines = queue.Queue(maxsize=64)

    def emit(line):
        with suppress(queue.Full):
            lines.put_nowait(line)

    def write():
        with suppress(OSError):
            while (line := lines.get()) is not None:
                data = (line + "\n").encode()
                while data:
                    data = data[os.write(fd, data) :]

    worker = threading.Thread(target=write, daemon=True)
    worker.start()
    try:
        yield emit
    finally:
        if lines.full():
            with suppress(queue.Empty):
                lines.get_nowait()
        lines.put_nowait(None)
        worker.join(timeout=0.1)


def report_decisions(rows, statistics, sequence, recording, progress):
    while sequence in rows and "outcome" in rows[sequence]:
        row = rows[sequence]
        if recording is not None:
            recording.latest = row
        if progress is None:
            sequence += 1
            continue
        thresholds = row["thresholds"]
        counts = statistics[
            thresholds["min_confidence"], thresholds["max_displacement_rad"]
        ]
        outcome = (
            "thresholds_changed" if row.get("thresholds_changed") else row["outcome"]
        )
        counts[outcome] += 1
        totals = " ".join(f"{name}={count}" for name, count in counts.items())
        decision = row.get("decision", {})
        progress(
            f"frame={sequence} min_confidence={thresholds['min_confidence']} "
            f"max_displacement_rad={thresholds['max_displacement_rad']} "
            f"choice={decision.get('choice')} confidence={decision.get('confidence')} "
            f"outcome={outcome} totals {totals}"
        )
        sequence += 1
    return sequence


async def run_hardware(
    node,
    config,
    board_node,
    api,
    goal,
    duration,
    stop,
    *,
    recording=None,
    progress=None,
    cli_args=None,
):
    import rclpy

    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Duration must be finite and positive")
    if node is None:
        config = copy.deepcopy(config)
    with ExitStack() as resources:
        try:
            node, bridge, subscriptions, ready = await connect_pan(
                node, config, board_node, stop, resources=resources, cli_args=cli_args
            )
        except InterruptedError:
            if stop.is_set():
                return {"outcome": "stopped"}, []
            raise

        refresh = bind_thresholds(node, bridge, resources=resources)
        statistics = defaultdict(Counter)
        sequence = 1
        goals = GoalChat(
            lambda: nullcontext(bridge),
            config,
            action_range_rad=bridge.action_range_rad,
        )
        router = DecisionsRequests(api, None, goals=goals)
        turn = asyncio.create_task(router.request(goal, 1))
        deadline = time.monotonic() + duration
        try:
            while not stop.is_set() and time.monotonic() < deadline:
                rclpy.spin_once(node, timeout_sec=0)
                refresh()
                if not ready():
                    raise RuntimeError("Lost or ambiguous ROS endpoint")
                sequence = report_decisions(
                    bridge.rows, statistics, sequence, recording, progress
                )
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
                subscriptions.close()
                shutdown = asyncio.create_task(goals.close())
                while not shutdown.done():
                    rclpy.spin_once(node, timeout_sec=0)
                    await asyncio.sleep(0.001)
                await shutdown
                await asyncio.gather(turn, return_exceptions=True)
                report_decisions(bridge.rows, statistics, sequence, recording, progress)
            if goals.task is not None and not goals.task.cancelled():
                goals.task.result()
        if turn.cancelled():
            if stop.is_set():
                return {"outcome": "stopped"}, list(bridge.rows.values())
            raise TimeoutError("Demo ended before routing completed")
        return turn.result(), list(bridge.rows.values())


async def main(args, progress):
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
        async with AsyncOpenAI(
            base_url="https://api.openai.com/v1", max_retries=0
        ) as api:

            async def run_once(duration, end, recording=None):
                report, rows = await run_hardware(
                    None,
                    config,
                    args.board_node,
                    api,
                    args.goal,
                    duration,
                    end,
                    recording=recording,
                    progress=progress,
                )
                for item in (report, *rows):
                    print(json.dumps(item, allow_nan=False))
                sys.stdout.flush()

            if not args.panel:
                await run_once(args.duration_seconds, stop)
                return
            pan_endpoint(config, args.board_node)
            if not math.isfinite(args.duration_seconds) or args.duration_seconds < 1:
                raise ValueError("Panel duration must be at least one second")
            node = rclpy.create_node("decisions_pan_panel")
            try:
                app = panel(
                    node,
                    config,
                    args.port,
                    run=run_once,
                    maximum=int(args.duration_seconds),
                    record_dir=args.record_dir,
                )
                runner = web.AppRunner(app, access_log=None)
                await runner.setup()
                try:
                    await web.TCPSite(runner, "127.0.0.1", args.port).start()
                    progress(f"Waiting for Start at http://127.0.0.1:{args.port}/")
                    await stop.wait()
                finally:
                    await runner.cleanup()
            finally:
                node.destroy_node()
    finally:
        rclpy.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        allow_abbrev=False, description="Run one bounded physical camera-head goal."
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--board-node", required=True)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--duration-seconds", type=float, required=True)
    parser.add_argument("--enable-motion", action="store_true", required=True)
    parser.add_argument(
        "--panel",
        action="store_true",
        help="Wait for Start on the local panel and allow repeated runs",
    )
    parser.add_argument(
        "--record-dir",
        type=Path,
        default=Path("output/decisions-live/recordings"),
        help="Local MP4 directory for panel runs",
    )
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with progress_output(sys.stderr.fileno()) as progress:
        asyncio.run(main(args, progress))
