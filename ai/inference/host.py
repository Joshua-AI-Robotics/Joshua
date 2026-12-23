from __future__ import annotations

import time
from contextlib import ExitStack
from typing import Any, Callable, List, NamedTuple, Optional, Sequence

from rclpy.node import Node
from rclpy.qos import QoSProfile
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket
from std_msgs.msg import Float32, UInt8MultiArray

from ai.inference.observation_codec import ObservationCodec
from ai.inference.runtime import ChoicePolicyAdapter, PolicyRuntime
from ai.inference.types import (
    ActionCommand,
    AdapterSpec,
    ChannelRole,
    ChannelSpec,
    Observation,
    TriggerMode,
)
from ai.models import registry
from ai.proto import ai_model_pb2
from config.proto import config_pb2
from robot.action.proto import action_pb2
from ros2.proto import ros2_data_type_pb2
from ros2.ros2_type_resolver import resolve_message_class_from_enum
from ros2.utils.qos_setting import create_qos_setting


class PacketInput(NamedTuple):
    receive: Callable[[PerceptionPacket], None]
    qos: QoSProfile


def subscribe_packets(
    node: Node, model: ai_model_pb2.SingleModel, bindings: Sequence[PacketInput]
):
    inputs = model.node.subscriptions
    if (
        len(inputs) != len(bindings)
        or any(not callable(binding.receive) for binding in bindings)
        or any(
            not sub.topic or sub.ros2_data_type != ros2_data_type_pb2.UINT8_MULTI_ARRAY
            for sub in inputs
        )
    ):
        raise ValueError("Expected one binding per configured packet subscription")

    def subscribe(topic, receive, qos):
        def callback(message):
            receive(PerceptionPacket.FromString(bytes(message.data)))

        return node.create_subscription(UInt8MultiArray, topic, callback, qos)

    with ExitStack() as cleanup:
        handles = []
        for sub, (receive, qos) in zip(inputs, bindings):
            handle = subscribe(sub.topic, receive, qos)
            cleanup.callback(node.destroy_subscription, handle)
            handles.append(handle)
        cleanup.pop_all()
        return tuple(handles)


class _Publisher(NamedTuple):
    instance: Any
    topic: str
    ros2_data_type: int


class InferenceHost(Node):
    """Model-agnostic ROS2 node hosting a single inference adapter."""

    def __init__(
        self,
        node_name: str,
        node_id: int,
        config: config_pb2.Config,
        *,
        choice_inputs: Sequence[PacketInput] | None = None,
        cli_args=None,
    ):
        super().__init__(node_name, cli_args=cli_args)

        with ExitStack() as startup:
            startup.callback(self.destroy_node)
            self.node_id = node_id
            self.config = config
            self.single_model_config = self._select_model_config()
            self._validate_node_config(choice_inputs is not None)

            self.adapter = registry.create_adapter(self.single_model_config, config)
            self.runtime = PolicyRuntime(
                self.adapter, validate_spec=self._validate_against_spec
            )
            self.packet_subscriptions = None
            startup.callback(self.shutdown)
            if choice_inputs is not None:
                if not isinstance(self.adapter, ChoicePolicyAdapter):
                    raise ValueError("Choice bindings require a choice adapter")
                self.packet_subscriptions = subscribe_packets(
                    self, self.single_model_config, choice_inputs
                )
            else:
                self._start_scalar()
            startup.pop_all()

    def _start_scalar(self) -> None:
        self._codec = ObservationCodec()
        spec = self.runtime.start()

        self._pub_handles: List[_Publisher] = []
        self._setup_publishers()
        self._setup_subscriptions()

        if spec.trigger_mode == TriggerMode.TICK:
            self.create_timer(1.0 / spec.tick_hz, self._on_tick)
            self.get_logger().info(f"Tick timer running at {spec.tick_hz} Hz.")

        cfg = self.single_model_config.node
        self.get_logger().info(
            f"Inference host '{self.get_name()}' started "
            f"(adapter={type(self.adapter).__name__}, "
            f"mode={TriggerMode.Name(spec.trigger_mode)}): "
            f"{', '.join(p.topic for p in cfg.publishers)} publish topics, "
            f"{', '.join(s.topic for s in cfg.subscriptions)} subscribe topics."
        )

    def _select_model_config(self) -> ai_model_pb2.SingleModel:
        """Pick the SingleModel entry whose node id matches this node."""
        models = self.config.ai.models.single_models
        if len(models) == 0:
            raise ValueError("No SingleModel entries found in config.ai.models")

        matches = [model for model in models if model.node.id == self.node_id]
        if len(matches) > 1:
            raise ValueError(f"Multiple SingleModel entries for node_id={self.node_id}")
        if not matches:
            raise ValueError(
                f"No SingleModel found with node_id={self.node_id} in config."
            )
        return matches[0]

    def _validate_node_config(self, choice: bool) -> None:
        """Generic, model-agnostic node validation."""
        cfg = self.single_model_config
        if cfg.model_type == ai_model_pb2.ModelType.MODEL_TYPE_INVALID:
            raise ValueError("Model type must be set in SingleModel config")

        if not choice and cfg.node.id == 0:
            raise ValueError("Node ID must be set in SingleModel config")

        if not choice and len(cfg.node.publishers) == 0:
            raise ValueError("At least one publisher is required in SingleModel config")

        if len(cfg.node.subscriptions) == 0:
            raise ValueError(
                "At least one subscription is required in SingleModel config"
            )

    def _validate_against_spec(self, spec: AdapterSpec) -> None:
        """Check the node wiring satisfies the adapter's declared schema."""
        cfg = self.single_model_config.node
        if self.packet_subscriptions is not None:
            if not spec.HasField("named_action_policy"):
                raise ValueError("Choice inputs require a named action policy")
            subscriptions = len(self.packet_subscriptions)
            publishers = 0
        elif spec.HasField("named_action_policy"):
            raise ValueError(
                "The host cannot dispatch named commands without choice inputs"
            )
        else:
            subscriptions = len(cfg.subscriptions)
            publishers = len(cfg.publishers)
        if subscriptions < spec.min_subscriptions:
            raise ValueError(
                f"Adapter requires >= {spec.min_subscriptions} subscriptions, "
                f"got {subscriptions}."
            )
        if publishers < spec.min_publishers:
            raise ValueError(
                f"Adapter requires >= {spec.min_publishers} publishers, "
                f"got {publishers}."
            )

    def _setup_publishers(self) -> None:
        qos_setting = create_qos_setting(self.single_model_config.node.qos_setting)
        for publisher in self.single_model_config.node.publishers:
            message_type = resolve_message_class_from_enum(publisher.ros2_data_type)
            instance = self.create_publisher(message_type, publisher.topic, qos_setting)
            self._pub_handles.append(
                _Publisher(
                    instance=instance,
                    topic=publisher.topic,
                    ros2_data_type=publisher.ros2_data_type,
                )
            )
            self.get_logger().info(
                f"Created publisher: {publisher.topic} "
                f"(type={message_type.__name__})"
            )

    def _setup_subscriptions(self) -> None:
        qos_setting = create_qos_setting(self.single_model_config.node.qos_setting)
        for index, subscription in enumerate(
            self.single_model_config.node.subscriptions
        ):
            message_type = resolve_message_class_from_enum(subscription.ros2_data_type)
            channel = ChannelSpec(
                index=index,
                topic=subscription.topic,
                ros2_data_type=subscription.ros2_data_type,
                role=self._codec.role_for(subscription.ros2_data_type),
            )
            self.create_subscription(
                message_type,
                subscription.topic,
                self._make_subscription_callback(channel),
                qos_setting,
            )
            self.get_logger().info(
                f"Created subscriber: {subscription.topic} "
                f"(type={message_type.__name__}, "
                f"role={ChannelRole.Name(channel.role)})"
            )

    def _make_subscription_callback(self, channel: ChannelSpec):
        def _callback(msg: Any):
            try:
                payload = self._codec.decode(channel.ros2_data_type, msg)
                observation = Observation(
                    channel_index=channel.index,
                    topic=channel.topic,
                    role=channel.role,
                    payload=payload,
                    timestamp_ns=time.time_ns(),
                )
                commands = self.runtime.submit(observation)
            except Exception as e:  # noqa: BLE001 - isolate adapter failures
                self.runtime.cancel_pending()
                self.get_logger().error(
                    f"Adapter failed handling '{channel.topic}': {e}"
                )
                return
            if commands:
                self._publish(commands)

        return _callback

    def _on_tick(self) -> None:
        try:
            commands = self.runtime.tick()
        except Exception as e:  # noqa: BLE001 - isolate adapter failures
            self.runtime.cancel_pending()
            self.get_logger().error(f"Adapter tick failed: {e}")
            return
        if commands:
            self._publish(commands)

    def _publish(self, commands: List[ActionCommand]) -> None:
        for command in commands:
            self._publish_one(command)

    def _publish_one(self, command: ActionCommand) -> None:
        try:
            if not 0 <= command.publisher_index < len(self._pub_handles):
                raise ValueError(
                    f"publisher_index {command.publisher_index} out of range "
                    f"(have {len(self._pub_handles)} publishers)."
                )
            publisher = self._pub_handles[command.publisher_index]

            if publisher.ros2_data_type != ros2_data_type_pb2.Ros2DataType.FLOAT32:
                raise ValueError(
                    "Unsupported inference publisher ros2_data_type: "
                    f"{publisher.ros2_data_type}. Only FLOAT32 is supported."
                )

            value = float(command.value)
            if command.normalized:
                limits = self._lookup_operational_limits_by_topic(publisher.topic)
                if limits is None:
                    raise ValueError(
                        "normalized output requires actuator limits for topic "
                        f"'{publisher.topic}'"
                    )
                # The inference host is the only Python consumer of this mapping.
                lower, upper = limits
                normalized = max(-1.0, min(1.0, value))
                value = max(
                    lower,
                    min(upper, lower + (normalized + 1.0) * (upper - lower) / 2.0),
                )

            ros_msg = Float32()
            ros_msg.data = value
            publisher.instance.publish(ros_msg)
        except Exception as e:  # noqa: BLE001 - never let publish kill the node
            self.runtime.cancel_pending()
            self.get_logger().error(
                f"Error publishing to publisher {command.publisher_index}: {e}"
            )

    def _lookup_operational_limits_by_topic(
        self, topic: str
    ) -> Optional[tuple[float, float]]:
        for single_action in self.config.robot.actions.single_actions:
            if single_action.action_type != action_pb2.ActionType.ACTUATOR:
                continue
            for subscription in single_action.node.subscriptions:
                if subscription.topic == topic:
                    actuator = single_action.actuator
                    return (
                        float(actuator.operational_lower_limit),
                        float(actuator.operational_upper_limit),
                    )
        return None

    def shutdown(self) -> None:
        try:
            self.runtime.close()
        except Exception as e:  # noqa: BLE001
            self.get_logger().error(f"Adapter close failed: {e}")
