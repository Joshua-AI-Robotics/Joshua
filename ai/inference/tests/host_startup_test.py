import asyncio
import os
import time
import unittest
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import call, create_autospec, patch

from ai.proto.ai_model_pb2 import RANDOM_NOISE
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.adapter import InferenceAdapter
from ai.inference.named_action_policy import (
    ChoiceAnswer,
    EvidenceSample,
    NoCommand,
    PolicyRequest,
    RequestId,
    SampleId,
)
from ai.inference.proto.named_action_policy_pb2 import NamedActionPolicy
from ai.inference.runtime import ChoicePolicyAdapter, Prediction
from ai.inference.types import ActionCommand, ActionSequence, AdapterSpec, TriggerMode
from config.proto.config_pb2 import Config
from ros2.proto.ros2_data_type_pb2 import FLOAT32, UINT8_MULTI_ARRAY
from ros2.utils.ros_python_paths import setup_import_paths

setup_import_paths()

import rclpy  # noqa: E402
from rclpy.qos import QoSProfile  # noqa: E402
from std_msgs.msg import Float32, UInt8MultiArray  # noqa: E402

from ai.inference.host import InferenceHost, PacketInput  # noqa: E402


class HostStartupTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        os.environ["ROS_LOG_DIR"] = os.environ["TEST_TMPDIR"]
        rclpy.init(args=[])
        self.addCleanup(rclpy.shutdown)
        self.config = Config()
        model = self.config.ai.models.single_models.add(model_type=RANDOM_NOISE)
        model.node.id = 1
        model.node.subscriptions.add(topic="input", ros2_data_type=FLOAT32)
        model.node.publishers.add(topic="output", ros2_data_type=FLOAT32)
        self.adapter = create_autospec(InferenceAdapter, instance=True)
        self.adapter.spec.return_value = AdapterSpec()
        factory = patch(
            "ai.inference.host.registry.create_adapter", return_value=self.adapter
        )
        self.factory = factory.start()
        self.addCleanup(factory.stop)

    def choice_model(self):
        model = self.config.ai.models.single_models[0]
        model.node.ClearField("publishers")
        model.node.id = 0
        sub = model.node.subscriptions[0]
        sub.topic = "choice_" + uuid.uuid4().hex
        sub.ros2_data_type = UINT8_MULTI_ARRAY
        self.adapter = create_autospec(ChoicePolicyAdapter, instance=True)
        self.adapter.settings = SimpleNamespace(
            policy=NamedActionPolicy(), deadline_ms=1000, max_receipt_age_ms=1000
        )
        self.factory.return_value = self.adapter
        return model

    def test_unbound_named_policy_closes_adapter_before_node_cleanup(self):
        self.adapter.spec.return_value.named_action_policy.version = 1
        destroy_node = InferenceHost.destroy_node

        def destroy_after_close(host):
            self.adapter.close.assert_called_once_with()
            return destroy_node(host)

        with patch.object(
            InferenceHost,
            "destroy_node",
            autospec=True,
            side_effect=destroy_after_close,
        ) as destroy, patch.object(InferenceHost, "_setup_publishers") as publishers:
            with self.assertRaisesRegex(ValueError, "cannot dispatch named"):
                InferenceHost("policy_startup_test", 1, self.config)
        self.assertEqual(
            self.adapter.method_calls,
            [call.validate(), call.initialize(), call.spec(), call.close()],
        )
        publishers.assert_not_called()
        destroy.assert_called_once()

    def test_choice_bindings_require_a_choice_adapter_and_all_packet_inputs(self):
        binding = PacketInput(self.fail, QoSProfile(depth=1))
        with self.assertRaisesRegex(ValueError, "choice adapter"):
            InferenceHost("choice_test", 1, self.config, choice_inputs=[binding])
        self.adapter.initialize.assert_not_called()
        model = self.choice_model()
        with self.assertRaisesRegex(ValueError, "one binding"):
            InferenceHost("choice_test", 0, self.config, choice_inputs=[])
        model.node.subscriptions[0].ros2_data_type = FLOAT32
        with self.assertRaisesRegex(ValueError, "packet subscription"):
            InferenceHost("choice_test", 0, self.config, choice_inputs=[binding])
        self.adapter.initialize.assert_not_called()

    def test_ambiguous_choice_node_id_fails_before_adapter_selection(self):
        model = self.choice_model()
        self.config.ai.models.single_models.add().CopyFrom(model)
        with self.assertRaisesRegex(ValueError, "Multiple SingleModel"):
            InferenceHost("choice_test", 0, self.config, choice_inputs=[])
        self.factory.assert_not_called()

    async def test_choice_session_rejects_invalid_spec_before_opening_predictor(self):
        for options, error in (
            (dict(min_subscriptions=2), "2 subscriptions, got 1"),
            (dict(min_publishers=1), "1 publishers, got 0"),
            (dict(trigger_mode=TriggerMode.TICK, tick_hz=50), "EVENT trigger"),
        ):
            with self.subTest(options=options):
                self.choice_model()
                self.adapter.spec.return_value = AdapterSpec(
                    named_action_policy=self.adapter.settings.policy.requirements,
                    **options,
                )
                host = InferenceHost(
                    "choice_test",
                    0,
                    self.config,
                    choice_inputs=[PacketInput(self.fail, QoSProfile(depth=1))],
                )
                try:
                    with self.assertRaisesRegex(ValueError, error):
                        async with host.runtime.session(
                            run="run",
                            config_id="config",
                            record=self.fail,
                            sink=self.fail,
                        ):
                            self.fail("Invalid session started")
                finally:
                    host.shutdown()
                    host.destroy_node()
                self.adapter.predictor.assert_not_called()
                self.adapter.initialize.assert_called_once_with()
                self.adapter.close.assert_called_once_with()

    def test_choice_subscriptions_roll_back_on_partial_startup(self):
        model = self.choice_model()
        model.node.subscriptions.add(topic="other", ros2_data_type=UINT8_MULTI_ARRAY)
        binding = PacketInput(self.fail, QoSProfile(depth=1))
        subscribe = InferenceHost.create_subscription
        destroy = InferenceHost.destroy_subscription

        def create(node, message_type, topic, callback, qos):
            if topic == "other":
                raise RuntimeError("subscription failed")
            return subscribe(node, message_type, topic, callback, qos)

        with patch.object(InferenceHost, "create_subscription", create), patch.object(
            InferenceHost, "destroy_subscription", autospec=True, side_effect=destroy
        ) as cleanup:
            with self.assertRaisesRegex(RuntimeError, "subscription failed"):
                InferenceHost(
                    "choice_test", 0, self.config, choice_inputs=[binding, binding]
                )
        cleanup.assert_called_once()
        self.adapter.initialize.assert_not_called()

    async def test_packets_drive_one_choice_session_and_shutdown_cancels_prediction(
        self,
    ):
        model = self.choice_model()
        policy = self.adapter.settings.policy
        policy.requirements.version = 1
        policy.requirements.evidence.add(
            name="input", kind=NamedActionPolicy.Evidence.TEXT
        )
        policy.requirements.joints.add(
            name="lift", unit=NamedActionPolicy.Joint.RADIANS, maximum=1
        )
        question = policy.questions.add(
            id="choose", inputs=["input"], joint_name="lift"
        )
        question.choices.add(label="up", position=0.4)
        self.adapter.spec.return_value = AdapterSpec(
            named_action_policy=policy.requirements, min_subscriptions=1
        )
        pending = asyncio.Event()
        commands = []
        events = []

        @asynccontextmanager
        async def predictor(settings, client):
            async def predict(request, question):
                if request.id.sequence == 2:
                    pending.set()
                    await asyncio.Future()
                return Prediction(ChoiceAnswer(request.id, question.id, "up"), {})

            yield predict

        def receive(packet):
            meta = packet.sample_metadata
            sample = EvidenceSample(
                "input",
                SampleId(meta.source_instance_id, 0, meta.sequence),
                packet.sensor.labels[0],
                meta.host_receipt_steady_ns,
            )
            session.submit(
                PolicyRequest(
                    1,
                    RequestId("run", "config", generation, meta.sequence),
                    "choose",
                    (sample,),
                )
            )

        self.adapter.predictor.side_effect = predictor
        host = InferenceHost(
            "choice_test",
            0,
            self.config,
            choice_inputs=[PacketInput(receive, QoSProfile(depth=1))],
        )
        self.addCleanup(host.destroy_node)
        self.adapter.initialize.assert_not_called()
        source = host.create_publisher(
            UInt8MultiArray, model.node.subscriptions[0].topic, 1
        )
        for _ in range(40):
            if source.get_subscription_count():
                break
            rclpy.spin_once(host, timeout_sec=0.05)
        self.assertEqual(source.get_subscription_count(), 1)
        async with host.runtime.session(
            run="run",
            config_id="config",
            clock=lambda: 10,
            record=events.append,
            sink=commands.append,
        ) as session:
            generation = session.start(
                trigger="input", sources={"input": ("sensor", 0)}
            )
            packet = PerceptionPacket()
            packet.sensor.labels.append("go")
            packet.sample_metadata.source_instance_id = "sensor"
            packet.sample_metadata.host_receipt_steady_ns = 10
            for seq in (1, 2):
                packet.sample_metadata.sequence = seq
                message = UInt8MultiArray(data=list(packet.SerializeToString()))
                source.publish(message)
                for _ in range(40):
                    rclpy.spin_once(host, timeout_sec=0.05)
                    await asyncio.sleep(0)
                    if commands and (seq == 1 or pending.is_set()):
                        break
            self.assertTrue(pending.is_set())
            host.shutdown()
        self.factory.assert_called_once()
        self.adapter.initialize.assert_called_once_with()
        self.adapter.on_observation.assert_not_called()
        self.adapter.close.assert_called_once_with()
        self.assertEqual(len(commands), 1)
        self.assertAlmostEqual(commands[0].outcome.position, 0.4)
        self.assertEqual(events[-1].evaluation.result.outcome, NoCommand.INACTIVE)

    def test_partial_initialization_preserves_startup_error_if_close_fails(self):
        self.adapter.initialize.side_effect = RuntimeError("initialization failed")
        self.adapter.close.side_effect = ValueError("close failed")
        with self.assertRaisesRegex(RuntimeError, "initialization failed"):
            InferenceHost("policy_startup_test", 1, self.config)
        self.adapter.spec.assert_not_called()
        self.adapter.close.assert_called_once_with()

    def test_ros_messages_cross_the_scalar_policy_runtime(self):
        node = self.config.ai.models.single_models[0].node
        prefix = "policy_test_" + uuid.uuid4().hex
        node.subscriptions[0].topic = prefix + "/input"
        node.publishers[0].topic = prefix + "/output"
        self.adapter.publisher_count = 1
        self.adapter.on_observation.return_value = [ActionCommand(0, 0.25)]
        host = InferenceHost(prefix, 1, self.config)
        self.addCleanup(host.destroy_node)
        self.addCleanup(host.shutdown)
        source = host.create_publisher(Float32, node.subscriptions[0].topic, 10)
        received = []
        host.create_subscription(Float32, node.publishers[0].topic, received.append, 10)
        for _ in range(50):
            if received:
                break
            source.publish(Float32(data=0.75))
            rclpy.spin_once(host, timeout_sec=0.1)
            rclpy.spin_once(host, timeout_sec=0.1)
        self.assertEqual(self.adapter.on_observation.call_args.args[0].payload, 0.75)
        self.assertEqual(received[0].data, 0.25)

    def test_scalar_adapter_stays_open_until_shutdown(self):
        host = InferenceHost("policy_startup_test", 1, self.config)
        self.addCleanup(host.destroy_node)
        self.adapter.close.assert_not_called()
        host.shutdown()
        self.adapter.close.assert_called_once_with()

    def test_sequence_publishes_one_batch_per_timer_tick(self):
        prefix = "sequence_" + uuid.uuid4().hex
        node = self.config.ai.models.single_models[0].node
        node.subscriptions[0].topic = prefix + "/input"
        node.publishers[0].topic = prefix + "/output"
        self.adapter.publisher_count = 1
        self.adapter.spec.return_value = AdapterSpec(
            trigger_mode=TriggerMode.TICK, tick_hz=20
        )
        self.adapter.on_tick.return_value = None
        self.adapter.on_observation.return_value = ActionSequence(
            ((ActionCommand(0, 0.25),), (ActionCommand(0, 0.75),)),
            expires_monotonic_ns=time.monotonic_ns() + 5_000_000_000,
        )
        host = InferenceHost(prefix, 1, self.config)
        self.addCleanup(host.destroy_node)
        self.addCleanup(host.shutdown)
        source = host.create_publisher(Float32, node.subscriptions[0].topic, 10)
        received = []
        host.create_subscription(Float32, node.publishers[0].topic, received.append, 10)
        for _ in range(100):
            if source.get_subscription_count() and host.count_subscribers(
                node.publishers[0].topic
            ):
                break
            rclpy.spin_once(host, timeout_sec=0.05)
        self.adapter.on_tick.reset_mock()
        with patch.object(host.runtime, "tick", wraps=host.runtime.tick) as tick:
            source.publish(Float32(data=1.0))
            for _ in range(100):
                if len(received) == 2:
                    break
                rclpy.spin_once(host, timeout_sec=0.05)
        self.assertEqual(tick.call_count - self.adapter.on_tick.call_count, 2)
        self.assertEqual([message.data for message in received], [0.25, 0.75])
        self.adapter.on_observation.assert_called_once()


if __name__ == "__main__":
    unittest.main()
