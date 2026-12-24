import heapq
import json
import struct
import sys
from itertools import chain

from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from demos.decisions_tracking.sample_validation import (
    require_position_unit,
    validate_sample,
)
from ros2.utils.ros_python_paths import setup_import_paths


def _events(path, topic, kind, calibrated_unit=""):
    setup_import_paths()
    import rosbag2_py
    from rclpy.serialization import deserialize_message
    from std_msgs.msg import UInt8MultiArray

    reader = rosbag2_py.SequentialReader()
    reader.open(
        rosbag2_py.StorageOptions(uri=str(path), storage_id=""),
        rosbag2_py.ConverterOptions("", ""),
    )
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    if types.get(topic) != "std_msgs/msg/UInt8MultiArray":
        raise ValueError(f"Expected a recorded PerceptionPacket topic at {topic}")
    reader.set_filter(rosbag2_py.StorageFilter(topics=[topic]))
    previous_packet = None
    while reader.has_next():
        _, serialized, _ = reader.read_next()
        data = deserialize_message(serialized, UInt8MultiArray).data
        packet = PerceptionPacket.FromString(bytes(data))
        meta = packet.sample_metadata
        validate_sample(packet, "image" if kind == "frame" else "position", topic)
        if kind == "position":
            require_position_unit(meta.native_unit, calibrated_unit, topic)
        if previous_packet is not None:
            previous = previous_packet.sample_metadata
            if (
                meta.host_clock_id != previous.host_clock_id
                or meta.source_instance_id != previous.source_instance_id
                or meta.host_receipt_steady_ns < previous.host_receipt_steady_ns
            ):
                raise ValueError(f"Source or clock discontinuity on {topic}")
            if meta.sequence == previous.sequence:
                if packet != previous_packet:
                    raise ValueError(f"Inconsistent cached sample on {topic}")
                continue
            if meta.sequence < previous.sequence:
                raise ValueError(f"Regressing sample sequence on {topic}")
        previous_packet = packet
        yield {"kind": kind, "at_ns": meta.host_receipt_steady_ns, "packet": packet}
    if previous_packet is None:
        raise ValueError(f"No recorded samples on {topic}")


def write_packets(path, frame_topic, joint_topic, calibrated_unit, output):
    streams = [
        _events(path, joint_topic, "position", calibrated_unit),
        _events(path, frame_topic, "frame"),
    ]
    position, frame = next(streams[0]), next(streams[1])

    def send(tag, payload):
        output.write(struct.pack("!cI", tag, len(payload)))
        output.write(payload)
        output.flush()

    joint = position["packet"].sample_metadata
    camera = frame["packet"].sample_metadata
    header = dict(
        camera_source=camera.source_instance_id,
        joint_source=joint.source_instance_id,
        host_clock_id=camera.host_clock_id,
        joint_clock_id=joint.host_clock_id,
        start_ns=min(position["at_ns"], frame["at_ns"]),
    )
    send(b"H", json.dumps(header).encode())
    for event in heapq.merge(
        chain([position], streams[0]),
        chain([frame], streams[1]),
        key=lambda e: e["at_ns"],
    ):
        send(
            b"F" if event["kind"] == "frame" else b"P",
            event["packet"].SerializeToString(),
        )
    send(b"D", b"")


if __name__ == "__main__":
    try:
        write_packets(*sys.argv[1:], sys.stdout.buffer)
    except Exception as exc:
        message = str(exc).encode()
        sys.stdout.buffer.write(struct.pack("!cI", b"E", len(message)) + message)
        sys.stdout.buffer.flush()
        sys.exit(1)
