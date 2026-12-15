import asyncio


class RosPanMotor:
    def __init__(self, node, topic, service_prefix):
        from std_msgs.msg import Float32
        from std_srvs.srv import Trigger

        self._message = Float32
        self._request = Trigger.Request
        self._publisher = node.create_publisher(Float32, topic, 1)
        self._enable = node.create_client(Trigger, f"{service_prefix}/enable")
        self._recover = node.create_client(Trigger, f"{service_prefix}/recover")
        self._stop = node.create_client(Trigger, f"{service_prefix}/stop")
        self._stopped = False

    def ready(self):
        return self._publisher.get_subscription_count() == 1 and all(
            client.service_is_ready()
            for client in (self._enable, self._recover, self._stop)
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
        self._publisher.publish(self._message(data=float(tick)))

    async def stop(self):
        await self._call(self._stop)
        self._stopped = True


def subscribe_pan_inputs(node, config, bridge):
    from rclpy.qos import qos_profile_sensor_data
    from robot.perception.proto.perception_packet_pb2 import PerceptionPacket
    from std_msgs.msg import UInt8MultiArray

    (model,) = config.ai.models.single_models
    camera, encoder = model.node.subscriptions
    if not camera.topic or not encoder.topic or camera.topic == encoder.topic:
        raise ValueError("Live tracking needs distinct camera and encoder topics")

    def subscribe(topic, receive):
        def callback(message):
            receive(PerceptionPacket.FromString(bytes(message.data)))

        return node.create_subscription(
            UInt8MultiArray, topic, callback, qos_profile_sensor_data
        )

    return subscribe(camera.topic, bridge.receive_frame), subscribe(
        encoder.topic, bridge.position
    )
