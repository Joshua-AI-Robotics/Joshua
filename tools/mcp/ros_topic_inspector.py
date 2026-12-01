import argparse
import array
import base64
import json
import math
import re
import sys
import time

from ros2.utils.ros_python_paths import setup_import_paths
from tools.mcp.ros_inspection import ros_report, valid_arguments

MAX_BYTES = 60 * 1024
MAX_ITEMS = 8192
MAX_DEPTH = 16
MAX_ENDPOINTS = 128
DISCOVERY_SECONDS = 1.0


def message_value(value, budget=None, depth=0):
    if budget is None:
        budget = [MAX_ITEMS, MAX_BYTES]
    budget[0] -= 1
    if budget[0] < 0 or budget[1] < 0 or depth > MAX_DEPTH:
        raise OverflowError("Message exceeds field/depth/size limits")
    if type(value).__module__ == "numpy":
        import numpy as np

        if isinstance(value, np.ndarray):
            if value.size > budget[0]:
                raise OverflowError("Message exceeds item limit")
            return message_value(value.tolist(), budget, depth)
    if hasattr(value, "get_fields_and_field_types"):
        return {
            key: message_value(getattr(value, key), budget, depth + 1)
            for key in value.get_fields_and_field_types()
        }
    if isinstance(value, (bytes, bytearray)) or (
        isinstance(value, array.array) and value.typecode == "B"
    ):
        budget[1] -= len(value) * 4 // 3 + 4
        if budget[1] < 0:
            raise OverflowError("Binary field exceeds output limit")
        return {"encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (list, tuple, array.array)):
        if len(value) > budget[0]:
            raise OverflowError("Message exceeds item limit")
        return [message_value(item, budget, depth + 1) for item in value]
    if isinstance(value, str):
        budget[1] -= len(value.encode("utf-8"))
        if budget[1] < 0:
            raise OverflowError("String field exceeds output limit")
        return value
    if type(value) is float and not math.isfinite(value):
        return {"nonfinite": str(value)}
    if type(value) in (int, float, bool) or value is None:
        return value
    raise ValueError("Unsupported message field representation")


def endpoint_value(endpoint):
    qos = endpoint.qos_profile
    return {
        "node_name": (
            None if endpoint.node_name == "_NODE_NAME_UNKNOWN_" else endpoint.node_name
        ),
        "node_namespace": (
            None
            if endpoint.node_namespace == "_NODE_NAMESPACE_UNKNOWN_"
            else endpoint.node_namespace
        ),
        "topic_type": endpoint.topic_type,
        "gid": bytes(endpoint.endpoint_gid).hex(),
        "qos": {
            "reliability": int(qos.reliability),
            "durability": int(qos.durability),
            "history": int(qos.history),
            "depth": qos.depth,
            "deadline_ns": qos.deadline.nanoseconds,
            "lifespan_ns": qos.lifespan.nanoseconds,
            "liveliness": int(qos.liveliness),
            "liveliness_lease_duration_ns": qos.liveliness_lease_duration.nanoseconds,
        },
    }


def topic_info(node, topic):
    publishers = node.get_publishers_info_by_topic(topic)
    subscribers = node.get_subscriptions_info_by_topic(topic)
    if len(publishers) + len(subscribers) > MAX_ENDPOINTS:
        raise OverflowError("Topic exceeds 128 endpoints")
    return {
        "topic": topic,
        "types": sorted({endpoint.topic_type for endpoint in publishers + subscribers}),
        "publishers": [endpoint_value(endpoint) for endpoint in publishers],
        "subscribers": [endpoint_value(endpoint) for endpoint in subscribers],
    }


def inspect_topic(operation, topic, timeout, domain_id):
    setup_import_paths()
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    from rclpy.serialization import deserialize_message
    from rclpy.validate_full_topic_name import validate_full_topic_name
    from rosidl_runtime_py.utilities import get_message

    if topic is not None:
        validate_full_topic_name(topic)
    context = rclpy.Context()
    rclpy.init(args=[], context=context, domain_id=domain_id)
    node = None
    executor = None
    try:
        node = rclpy.create_node(
            "joshua_mcp_inspector",
            context=context,
            enable_rosout=False,
            start_parameter_services=False,
        )
        start = time.monotonic()
        deadline = start + timeout
        discovery_end = start + min(DISCOVERY_SECONDS, timeout)
        if operation != "read_ros_topic_once":
            while time.monotonic() < discovery_end:
                time.sleep(min(0.02, max(0, discovery_end - time.monotonic())))
        if operation == "list_ros_topics":
            topics = node.get_topic_names_and_types()
            if len(topics) > 256:
                raise OverflowError("Graph exceeds 256 topics")
            return (
                "OK",
                {
                    "topics": [
                        {"name": name, "types": sorted(types)}
                        for name, types in sorted(topics)
                    ]
                },
                "",
            )
        info = topic_info(node, topic)
        while not info["publishers"] and time.monotonic() < deadline:
            if operation == "get_ros_topic_info" and info["types"]:
                break
            time.sleep(0.02)
            info = topic_info(node, topic)
        if operation == "get_ros_topic_info":
            if not info["types"]:
                return "NOT_FOUND", {}, "Topic was not observed during discovery"
            return "OK", info, ""
        if len(info["types"]) > 1:
            return "FAILED_PRECONDITION", {}, "Topic advertises multiple message types"
        if not info["publishers"]:
            return "NOT_FOUND", {}, "No publisher was observed during discovery"
        message_type = info["types"][0]
        if not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]*/msg/[A-Za-z][A-Za-z0-9_]*", message_type
        ):
            return "UNIMPLEMENTED", {}, "Unsupported ROS message type name"
        try:
            cls = get_message(message_type)
        except (ImportError, AttributeError, ValueError):
            return (
                "UNIMPLEMENTED",
                {},
                "The advertised ROS message type is not installed",
            )
        received_messages = []

        def receive(raw):
            received_messages.append((raw, time.monotonic_ns()))

        node.create_subscription(
            cls,
            topic,
            receive,
            QoSProfile(
                depth=1,
                reliability=ReliabilityPolicy.BEST_EFFORT,
                durability=DurabilityPolicy.VOLATILE,
            ),
            raw=True,
        )
        executor = SingleThreadedExecutor(context=context)
        executor.add_node(node)
        while time.monotonic() < deadline:
            if len(topic_info(node, topic)["types"]) > 1:
                return (
                    "FAILED_PRECONDITION",
                    {},
                    "Topic advertises multiple message types",
                )
            executor.spin_once(
                timeout_sec=min(0.02, max(0, deadline - time.monotonic()))
            )
            if not received_messages:
                continue
            raw, receipt_ns = received_messages[0]
            if len(raw) > MAX_BYTES:
                raise OverflowError("Serialized ROS message exceeds 60 KiB")
            current = topic_info(node, topic)
            if current["types"] != [message_type]:
                return "ABORTED", {}, "Topic type changed while reading"
            payload = message_value(deserialize_message(raw, cls))
            return (
                "OK",
                {
                    "topic": topic,
                    "type": message_type,
                    "message": payload,
                    "receipt_monotonic_ns": receipt_ns,
                    "receipt_clock": "helper-local-monotonic",
                    "source_timestamp_ns": None,
                    "source_timestamp_semantics": "unavailable",
                    "publisher_gid": None,
                    "publisher_association": "unknown",
                    "observed_publishers": current["publishers"],
                    "acquisition_freshness": "unknown",
                },
                "",
            )
        return (
            "DEADLINE_EXCEEDED",
            {},
            "No live message arrived before the read deadline",
        )
    finally:
        if executor is not None:
            executor.shutdown()
        if node is not None:
            node.destroy_node()
        context.try_shutdown()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--operation", required=True)
    parser.add_argument("--domain-id", type=int, required=True)
    parser.add_argument("--topic")
    parser.add_argument("--timeout-seconds", type=float, default=3.0)
    args = parser.parse_args(argv)
    arguments = {} if args.topic is None else {"topic": args.topic}
    if args.operation == "read_ros_topic_once":
        arguments["timeout_seconds"] = args.timeout_seconds
    if not valid_arguments(args.operation, arguments) or not 0 <= args.domain_id <= 232:
        parser.error("Invalid ROS inspection arguments")
    try:
        code, data, message = inspect_topic(
            args.operation, args.topic, args.timeout_seconds, args.domain_id
        )
        report = ros_report(args.operation, code, message, args.domain_id, data)
        encoded = json.dumps(report, allow_nan=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_BYTES:
            raise OverflowError("ROS inspection report exceeds 60 KiB")
    except OverflowError as error:
        report = ros_report(
            args.operation, "RESOURCE_EXHAUSTED", str(error), args.domain_id
        )
    except (ImportError, ModuleNotFoundError):
        report = ros_report(
            args.operation,
            "UNAVAILABLE",
            "Native ROS Python support is unavailable",
            args.domain_id,
        )
    except Exception as error:
        report = ros_report(
            args.operation,
            "UNAVAILABLE",
            "Native ROS inspection failed: " + type(error).__name__,
            args.domain_id,
        )
    print(json.dumps(report, allow_nan=False, separators=(",", ":")))
    return 0 if report["status_code"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
