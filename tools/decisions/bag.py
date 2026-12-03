import heapq
import uuid
from itertools import chain

from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ros2.proto import ros2_data_type_pb2
from ros2.utils.ros_python_paths import setup_import_paths


def _events(path, topic, kind):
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


def bag_trace(config, path):
    (model,) = config.ai.models.single_models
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
    frames = _events(path, bindings[0].topic, "frame")
    positions = _events(path, bindings[1].topic, "position")
    try:
        frame, position = next(frames), next(positions)
    except StopIteration as exc:
        raise ValueError("The bag must contain both frames and joint feedback") from exc
    camera = frame["packet"].sample_metadata
    joint = position["packet"].sample_metadata
    if not camera.host_clock_id or camera.host_clock_id != joint.host_clock_id:
        raise ValueError("Camera and joint receipt clocks must share a domain")
    return {
        "run": uuid.uuid4().hex,
        "host_clock_id": camera.host_clock_id,
        "camera_source": camera.source_instance_id,
        "joint_source": joint.source_instance_id,
        "start_ns": min(frame["at_ns"], position["at_ns"]),
        "events": heapq.merge(
            chain([position], positions),
            chain([frame], frames),
            key=lambda event: event["at_ns"],
        ),
    }
