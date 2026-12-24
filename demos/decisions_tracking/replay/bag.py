import asyncio
import json
import os
import struct
import uuid
from contextlib import asynccontextmanager

from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.manifest import repo_root
from demos.decisions_tracking.sample_validation import (
    require_same_clock,
    tracking_topics,
)


async def _read_message(stream):
    try:
        header = await stream.readexactly(5)
    except asyncio.IncompleteReadError as exc:
        if exc.partial:
            raise ValueError("Incomplete bag reader header") from exc
        return None
    tag, size = struct.unpack("!cI", header)
    try:
        data = await stream.readexactly(size)
    except asyncio.IncompleteReadError as exc:
        raise ValueError("Incomplete bag reader payload") from exc
    if tag == b"E":
        raise ValueError(data.decode())
    return tag, data


@asynccontextmanager
async def bag_trace(config, path):
    (model,) = config.ai.models.single_models
    (question,) = model.openai_decisions_config.policy.questions
    camera, encoder = tracking_topics(model)
    reader = await asyncio.create_subprocess_exec(
        repo_root() / "demos/decisions_tracking/bag_reader",
        path,
        camera,
        encoder,
        question.tracking.calibration.native_unit,
        env={**os.environ, "RCUTILS_LOGGING_USE_STDOUT": "0"},
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        message = await _read_message(reader.stdout)
        if message is None or message[0] != b"H":
            raise ValueError("Missing bag reader header")
        trace = json.loads(message[1])
        require_same_clock(trace["host_clock_id"], trace.pop("joint_clock_id"))

        async def events():
            while (message := await _read_message(reader.stdout)) is not None:
                tag, data = message
                if tag == b"D":
                    return
                packet = PerceptionPacket.FromString(data)
                yield {
                    "kind": {b"F": "frame", b"P": "position"}[tag],
                    "at_ns": packet.sample_metadata.host_receipt_steady_ns,
                    "packet": packet,
                }
            raise ValueError("Bag reader exited before completing playback")

        yield dict(trace, run=uuid.uuid4().hex, events=events())
    finally:
        if reader.returncode is None:
            try:
                reader.kill()
            except ProcessLookupError:
                pass
        while await reader.stdout.read(65536):
            pass
        await reader.wait()
