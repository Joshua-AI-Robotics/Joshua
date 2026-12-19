import math
from pathlib import Path

from ros2.proto import ros2_data_type_pb2


def validate_sample(packet, expected, topic):
    actual = packet.WhichOneof("data_type")
    if actual != expected:
        raise ValueError(
            f"Expected {expected} on {topic}, got {actual or 'no payload'}"
        )
    meta = packet.sample_metadata
    if (
        not meta.source_instance_id
        or not meta.HasField("sequence")
        or not meta.HasField("host_receipt_steady_ns")
        or not math.isfinite(packet.timestamp)
    ):
        raise ValueError(f"Invalid sample identity or timestamp on {topic}")


def require_position_unit(unit, calibrated_unit, topic):
    if unit != "rad" and (not unit or unit != calibrated_unit):
        raise ValueError(
            f"Encoder unit {unit!r} on {topic} requires a matching preset calibration"
        )


def require_same_clock(clock, other):
    if not clock or clock == "unavailable" or clock != other:
        raise ValueError("Samples must share a known host receipt clock")


def tracking_topics(model):
    bindings = model.node.subscriptions
    if (
        len(bindings) != 2
        or bindings[0].topic == bindings[1].topic
        or any(
            not sub.topic or sub.ros2_data_type != ros2_data_type_pb2.UINT8_MULTI_ARRAY
            for sub in bindings
        )
    ):
        raise ValueError(
            "Expected distinct frame and joint packet subscriptions in the preset"
        )
    return bindings[0].topic, bindings[1].topic


def local_receipt_clock():
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not boot:
        raise ValueError("Missing local boot clock")
    return "linux-monotonic:" + boot
