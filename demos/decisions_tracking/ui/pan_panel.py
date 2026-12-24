import argparse
import asyncio
import io
import json
import logging
import math
import secrets
import time
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

from aiohttp import WSMsgType, web
from google.protobuf.message import DecodeError
from PIL import Image
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from demos.decisions_tracking.hardware.live_pan_tracking import TrackingThresholds
from demos.decisions_tracking.hardware.pan_command import (
    configured_pan_range,
    tracking_action,
)
from demos.decisions_tracking.hardware.ros_pan import camera_qos
from demos.decisions_tracking.pan_tracking import _rgb, load_tracking_config
from demos.decisions_tracking.sample_validation import (
    local_receipt_clock,
    require_same_clock,
    tracking_topics,
    validate_sample,
)
from demos.decisions_tracking.ui.pan_recording import PanRecording
from ros2.utils.ros_python_paths import setup_import_paths


def jpeg(packet):
    frame = _rgb(packet.image)
    buffer = io.BytesIO()
    with Image.frombytes("RGB", (frame.width, frame.height), frame.pixels) as image:
        image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


async def call(client, request):
    if not client.service_is_ready():
        raise web.HTTPServiceUnavailable()
    future = client.call_async(request)
    deadline = time.monotonic() + 0.75
    try:
        while not future.done():
            if time.monotonic() >= deadline:
                raise web.HTTPGatewayTimeout()
            await asyncio.sleep(0.005)
        return future.result()
    finally:
        if not future.done():
            future.cancel()


def panel(node, config, port, *, run=None, maximum=None, record_dir=None):
    import rclpy
    from rcl_interfaces.srv import GetParameters, SetParametersAtomically
    from rclpy.parameter import Parameter
    from std_msgs.msg import UInt8MultiArray

    (model,) = config.ai.models.single_models
    settings = model.openai_decisions_config
    defaults = asdict(TrackingThresholds.from_settings(settings))
    (question,) = settings.policy.questions
    action = tracking_action(config, question.joint_name)
    low, high = configured_pan_range(action.actuator, question.tracking.calibration)
    topic, _ = tracking_topics(model)
    clock = local_receipt_clock()
    age = settings.max_receipt_age_ms * 1_000_000
    frame = None
    recording = None
    videos = {}
    tab_ticket = None
    tab_socket = None
    prefix = "/decisions_pan_demo/"
    reader = node.create_client(GetParameters, prefix + "get_parameters")
    writer = node.create_client(
        SetParametersAtomically, prefix + "set_parameters_atomically"
    )

    def receive(message):
        nonlocal frame
        frame = None
        packet = PerceptionPacket()
        try:
            packet.ParseFromString(bytes(message.data))
            validate_sample(packet, "image", topic)
            require_same_clock(clock, packet.sample_metadata.host_clock_id)
            if packet.sample_metadata.measurement_valid:
                frame = packet
                if recording is not None and not stop.is_set() and remaining_ns():
                    recording.offer(packet)
        except (DecodeError, ValueError):
            return

    node.create_subscription(UInt8MultiArray, topic, receive, camera_qos())

    def remaining_ns():
        if frame is None or node.count_publishers(topic) != 1:
            return 0
        elapsed = time.monotonic_ns() - frame.sample_metadata.host_receipt_steady_ns
        return age - elapsed if 0 <= elapsed < age else 0

    async def camera(request):
        remaining = remaining_ns()
        if not remaining:
            raise web.HTTPServiceUnavailable()
        try:
            data = jpeg(frame)
        except ValueError:
            raise web.HTTPServiceUnavailable()
        return web.Response(
            body=data,
            content_type="image/jpeg",
            headers={"X-Frame-TTL-Ms": str(remaining // 1_000_000)},
        )

    task = None
    stop = asyncio.Event()
    started = None
    duration = maximum
    failed = False
    ticket = secrets.token_urlsafe()

    def run_state():
        if failed:
            return "fault"
        if task is None or task.done():
            return "idle"
        return "stopping" if stop.is_set() else "running"

    def status():
        state = run_state()
        return web.json_response(
            dict(
                state=state,
                run_id=recording.path.stem if recording else None,
                recording=recording is not None
                and not stop.is_set()
                and not recording.worker.done(),
                recording_error=recording is not None
                and recording.worker.done()
                and recording.path.name not in videos,
                dropped=recording.dropped if recording else 0,
                overlay=recording.overlay if recording else None,
                videos=list(videos),
                duration=duration,
                ticket=ticket if state == "idle" else None,
                elapsed=(
                    int(time.monotonic() - started)
                    if state in ("running", "stopping")
                    else 0
                ),
            )
        )

    async def track():
        nonlocal failed
        try:
            await run(duration, stop, recording)
        except Exception:
            failed = True
            logging.exception("Tracking failed. Check the hardware before restarting.")
        finally:
            stop.set()
            if tab_socket is not None and not tab_socket.closed:
                with suppress(ConnectionError, asyncio.TimeoutError):
                    await asyncio.wait_for(tab_socket.send_str("stop"), 0.5)
            path = await recording.finish()
            if path is not None:
                videos[path.name] = path
                logging.info("Saved %s", path)

    async def video(request):
        path = videos.get(request.match_info["name"])
        if path is None or not path.is_file() or path.is_symlink():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "video/mp4"})

    async def tab_video(request):
        nonlocal tab_ticket, tab_socket
        if (
            request.headers.get("Origin") != "http://" + request.host
            or tab_ticket is None
            or request.match_info["ticket"] != tab_ticket
            or stop.is_set()
        ):
            raise web.HTTPForbidden()
        tab_ticket = None
        current = recording
        path = current.path.with_name(current.path.stem + "-panel.mp4")
        partial = path.with_suffix(".part")
        ws = web.WebSocketResponse(max_msg_size=16 * 1024 * 1024, compress=False)
        await ws.prepare(request)
        if current is not recording or stop.is_set():
            await ws.close()
            return ws
        tab_socket = ws
        size = 0
        has_media = False
        limit = (duration + 15) * 2_000_000
        try:
            partial.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with partial.open("xb") as output:
                while True:
                    message = await ws.receive(timeout=30)
                    if (
                        message.type == WSMsgType.TEXT
                        and message.data == "finish"
                        and has_media
                    ):
                        break
                    if message.type != WSMsgType.BINARY or not message.data:
                        return ws
                    if not size and message.data[4:8] != b"ftyp":
                        return ws
                    size += len(message.data)
                    if size > limit:
                        return ws
                    has_media = has_media or b"mdat" in message.data
                    await asyncio.to_thread(output.write, message.data)
            partial.replace(path)
            videos[path.name] = path
            await ws.send_str("saved")
        except (OSError, asyncio.TimeoutError):
            logging.exception("Failed to save panel video")
        finally:
            if tab_socket is ws:
                tab_socket = None
            partial.unlink(missing_ok=True)
            await ws.close()
        return ws

    async def control(request):
        nonlocal task, started, duration, ticket, recording, tab_ticket, tab_socket
        if request.path == "/start":
            try:
                body = await request.json()
                seconds = body["seconds"]
                overlay = body.get("overlay", True)
                capture_tab = body.get("capture_tab", False)
            except (ValueError, KeyError, TypeError):
                raise web.HTTPBadRequest()
            if (
                type(overlay) is not bool
                or type(capture_tab) is not bool
                or type(seconds) is not int
                or not 1 <= seconds <= maximum
            ):
                raise web.HTTPBadRequest()
            if (
                failed
                or body.get("ticket") != ticket
                or (task is not None and not task.done())
            ):
                raise web.HTTPConflict()
            if not remaining_ns() or reader.service_is_ready():
                raise web.HTTPServiceUnavailable()
            tab_ticket = ticket if capture_tab else None
            tab_socket = None
            ticket = secrets.token_urlsafe()
            stop.clear()
            started = time.monotonic()
            duration = seconds
            recording = PanRecording(record_dir, overlay)
            task = asyncio.create_task(track())
        elif request.path == "/stop":
            ticket = secrets.token_urlsafe()
            stop.set()
        return status()

    def require_active_run(request):
        if run is not None and (
            run_state() != "running"
            or request.headers.get("X-Run-Id") != recording.path.stem
        ):
            raise web.HTTPConflict(text="Tracking run changed or inactive")

    async def thresholds(request):
        require_active_run(request)
        if request.method == "POST":
            try:
                updates = await request.json()
                require_active_run(request)
                if (
                    not isinstance(updates, dict)
                    or not updates
                    or updates.keys() - defaults.keys()
                ):
                    raise ValueError()
                parameters = []
                for name, value in updates.items():
                    if type(value) not in (float, int) or not math.isfinite(value):
                        raise ValueError()
                    parameters.append(
                        Parameter(name, value=float(value)).to_parameter_msg()
                    )
            except (ValueError, OverflowError):
                raise web.HTTPBadRequest()
            if not remaining_ns():
                raise web.HTTPServiceUnavailable()
            reply = await call(
                writer, SetParametersAtomically.Request(parameters=parameters)
            )
            if not reply.result.successful:
                raise web.HTTPBadRequest(text=reply.result.reason)
            require_active_run(request)
        response = await call(reader, GetParameters.Request(names=list(defaults)))
        require_active_run(request)
        if len(response.values) != len(defaults) or any(
            p.type != Parameter.Type.DOUBLE.value for p in response.values
        ):
            raise web.HTTPServiceUnavailable()
        return web.json_response(
            {k: p.double_value for k, p in zip(defaults, response.values)}
        )

    html = (
        Path(__file__)
        .with_suffix(".html")
        .read_text()
        .replace(
            "PANEL_CONFIG",
            json.dumps(dict(defaults=defaults, span=high - low, maximum=maximum)),
        )
    )

    async def capture_script(request):
        return web.FileResponse(Path(__file__).with_name("tab_capture.js"))

    async def index(request):
        return web.Response(text=html, content_type="text/html")

    @web.middleware
    async def local(request, handler):
        if request.host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            raise web.HTTPForbidden()
        if request.method == "POST":
            if request.headers.get("Origin") != "http://" + request.host:
                raise web.HTTPForbidden()
            if request.content_type != "application/json":
                raise web.HTTPUnsupportedMediaType()
        response = await handler(request)
        if response.prepared:
            return response
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        return response

    async def spin():
        while rclpy.ok():
            rclpy.spin_once(node, timeout_sec=0)
            await asyncio.sleep(0.003)

    async def shutdown(app):
        stop.set()

    async def events(app):
        spinner = asyncio.create_task(spin())
        try:
            yield
        finally:
            stop.set()
            if task is not None:
                await task
            spinner.cancel()
            with suppress(asyncio.CancelledError):
                await spinner

    app = web.Application(middlewares=[local], client_max_size=1024)
    app.on_shutdown.append(shutdown)
    app.cleanup_ctx.append(events)
    app.add_routes(
        [
            web.get("/", index),
            web.get("/tab_capture.js", capture_script),
            web.get("/frame.jpg", camera),
            web.get("/thresholds", thresholds),
            web.post("/thresholds", thresholds),
        ]
    )
    if run is not None:
        if record_dir is None:
            raise ValueError("Operator runs need a recording directory")
        app.add_routes(
            [
                web.get("/recordings/{name}", video),
                web.get("/tab-video/{ticket}", tab_video),
                web.get("/run", control),
                web.post("/start", control),
                web.post("/stop", control),
            ]
        )
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    config = load_tracking_config(args.config)
    setup_import_paths()
    import rclpy
    from rclpy.signals import SignalHandlerOptions

    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    try:
        node = rclpy.create_node("decisions_pan_panel")
        try:
            web.run_app(
                panel(node, config, args.port),
                host="127.0.0.1",
                port=args.port,
                access_log=None,
            )
        finally:
            node.destroy_node()
    finally:
        rclpy.shutdown()
