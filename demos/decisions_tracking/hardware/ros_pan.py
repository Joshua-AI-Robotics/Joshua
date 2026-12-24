import asyncio
from contextlib import ExitStack

from demos.decisions_tracking.sample_validation import tracking_topics


class RosPanMotor:
    def __init__(self, node, topic, service_prefix, *, feedback_topic=None):
        from std_msgs.msg import Float32
        from std_srvs.srv import Trigger

        self._node = node
        self._feedback_topic = feedback_topic
        self._board, _ = service_prefix.rsplit("/", 1)
        self._message = Float32
        self._request = Trigger.Request
        with ExitStack() as handles:
            self._publisher = node.create_publisher(Float32, topic, 1)
            handles.callback(node.destroy_publisher, self._publisher)

            def client(name):
                service = node.create_client(Trigger, f"{service_prefix}/{name}")
                handles.callback(node.destroy_client, service)
                return service

            self._enable = client("enable")
            self._disable = client("disable")
            self._stop = client("stop")
            self._handles = handles.pop_all()

    def close(self):
        self._handles.close()

    def _on_board(self, endpoints):
        if len(endpoints) != 1:
            return False
        (endpoint,) = endpoints
        return (
            f"{endpoint.node_namespace.rstrip('/')}/{endpoint.node_name}" == self._board
        )

    def ready(self):
        if self._feedback_topic is not None and not self._on_board(
            self._node.get_publishers_info_by_topic(self._feedback_topic)
        ):
            return False
        topic = self._publisher.topic_name
        subscribers = self._node.get_subscriptions_info_by_topic(topic)
        return (
            self._on_board(subscribers)
            and self._node.count_publishers(topic) == 1
            and self._publisher.get_subscription_count() == 1
            and all(
                client.service_is_ready()
                for client in (self._enable, self._disable, self._stop)
            )
        )

    async def _call(self, client):
        future = client.call_async(self._request())
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 0.6
            while not future.done():
                if loop.time() >= deadline:
                    raise asyncio.TimeoutError()
                await asyncio.sleep(0.001)
            reply = future.result()
        finally:
            if not future.done():
                future.cancel()
        if not reply.success:
            raise RuntimeError(f"{client.srv_name}: {reply.message}")

    async def enable(self):
        if not self.ready():
            raise RuntimeError("Pan endpoint unavailable or ambiguous")
        await self._call(self._enable)

    def publish(self, tick):
        if not self.ready():
            raise RuntimeError("Pan endpoint unavailable or ambiguous")
        self._publisher.publish(self._message(data=float(tick)))

    async def disable(self):
        try:
            await self._call(self._disable)
        except Exception:
            await self.stop()
            raise

    async def stop(self):
        await self._call(self._stop)


def camera_qos():
    from rclpy.qos import QoSProfile, ReliabilityPolicy

    return QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE)


def pan_inputs(config, receive_frame, position):
    from rclpy.qos import qos_profile_sensor_data

    from ai.inference.host import PacketInput

    (model,) = config.ai.models.single_models
    tracking_topics(model)
    return PacketInput(receive_frame, camera_qos()), PacketInput(
        position, qos_profile_sensor_data
    )


def subscribe_pan_inputs(node, config, receive_frame, position):
    from ai.inference.host import subscribe_packets

    (model,) = config.ai.models.single_models
    return subscribe_packets(node, model, pan_inputs(config, receive_frame, position))
