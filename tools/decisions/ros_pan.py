import asyncio

from tools.decisions.sample_validation import tracking_topics


class RosPanMotor:
    def __init__(self, node, topic, service_prefix):
        from std_msgs.msg import Float32
        from std_srvs.srv import Trigger

        self._node = node
        self._board, _ = service_prefix.rsplit("/", 1)
        self._message = Float32
        self._request = Trigger.Request
        self._publisher = node.create_publisher(Float32, topic, 1)
        self._enable = node.create_client(Trigger, f"{service_prefix}/enable")
        self._recover = node.create_client(Trigger, f"{service_prefix}/recover")
        self._stop = node.create_client(Trigger, f"{service_prefix}/stop")
        self._stopped = False

    def ready(self):
        topic = self._publisher.topic_name
        subscribers = self._node.get_subscriptions_info_by_topic(topic)
        if len(subscribers) != 1 or self._node.count_publishers(topic) != 1:
            return False
        (endpoint,) = subscribers
        name = f"{endpoint.node_namespace.rstrip('/')}/{endpoint.node_name}"
        return (
            name == self._board
            and self._publisher.get_subscription_count() == 1
            and all(
                client.service_is_ready()
                for client in (self._enable, self._recover, self._stop)
            )
        )

    async def _call(self, client):
        future = client.call_async(self._request())
        try:

            async def response():
                while not future.done():
                    await asyncio.sleep(0.001)
                return future.result()

            reply = await asyncio.wait_for(response(), 0.6)
        finally:
            if not future.done():
                future.cancel()
        if not reply.success:
            raise RuntimeError(f"{client.srv_name}: {reply.message}")

    async def enable(self):
        if not self.ready():
            raise RuntimeError("Pan endpoint unavailable or ambiguous")
        if self._stopped:
            await self._call(self._recover)
            self._stopped = False
        await self._call(self._enable)

    def publish(self, tick):
        if not self.ready():
            raise RuntimeError("Pan endpoint unavailable or ambiguous")
        self._publisher.publish(self._message(data=float(tick)))

    async def stop(self):
        await self._call(self._stop)
        self._stopped = True


def subscribe_pan_inputs(node, config, receive_frame, position):
    from rclpy.qos import qos_profile_sensor_data
    from robot.perception.proto.perception_packet_pb2 import PerceptionPacket
    from std_msgs.msg import UInt8MultiArray

    (model,) = config.ai.models.single_models
    camera, encoder = tracking_topics(model)

    def subscribe(topic, receive):
        def callback(message):
            receive(PerceptionPacket.FromString(bytes(message.data)))

        return node.create_subscription(
            UInt8MultiArray, topic, callback, qos_profile_sensor_data
        )

    return subscribe(camera, receive_frame), subscribe(encoder, position)
