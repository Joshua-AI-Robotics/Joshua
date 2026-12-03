import math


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
