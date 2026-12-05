import argparse
import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import mujoco
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.manifest import repo_root
from config.proto.config_pb2 import General
from simulation.mujoco.engine import MuJoCoEngine
from simulation.proto import simulation_pb2
from tools.decisions.tracking_replay import TrackingReplay, load_tracking_config
from tools.mcp.decisions_server import serve_chat
from tools.mcp.goal_chat import GoalChat


class SimulationGoalSession(TrackingReplay):
    def __init__(self, config, engine):
        now = time.monotonic_ns
        super().__init__(
            config,
            dict(
                run=uuid.uuid4().hex,
                start_ns=now(),
                host_clock_id="host-steady",
                camera_source="mujoco-camera",
                joint_source="mujoco-joint",
            ),
        )
        self.now = now
        self.engine = engine
        self.camera = config.simulation.offscreen
        self.joint = self.question.joint_name
        joint_id = engine.model.joint(self.joint).id
        (self.actuator,) = [
            index
            for index, (target, _) in enumerate(engine.model.actuator_trnid)
            if target == joint_id
            and engine.model.actuator_trntype[index] == mujoco.mjtTrn.mjTRN_JOINT
        ]

    def packet(self, sequence, source, unit, receipt_ns):
        packet = PerceptionPacket(timestamp=self.engine.data.time)
        meta = packet.sample_metadata
        meta.sequence = sequence
        meta.source_instance_id = self.trace[source]
        meta.host_clock_id = self.trace["host_clock_id"]
        meta.native_unit = unit
        meta.host_receipt_steady_ns = receipt_ns
        meta.measurement_valid = True
        return packet

    def dispatch(self, result):
        super().dispatch(result)
        self.engine.set_ctrl(self.actuator, result.outcome.position)

    async def run(self, api):
        async with self.adapter.session(
            run=self.trace["run"],
            config_id=self.config_id,
            record=self.record,
            sink=self.dispatch,
            client=api,
            latest_feedback=self.completion_feedback,
            clock=self.now,
        ) as session:
            generation = session.start(
                trigger="frame",
                sources={
                    "frame": (self.trace["camera_source"], 0),
                    "goal": ("operator", 0),
                },
                feedback=(self.trace["joint_source"], 0),
            )
            self.session = session
            sequence = 0
            next_image_ns = 0
            try:
                while True:
                    self.engine.step(max(1, round(0.01 / self.engine.timestep)))
                    sequence += 1
                    now = self.now()
                    pan = self.packet(sequence, "joint_source", "rad", now)
                    pan.position.position = self.engine.get_qpos(self.joint)
                    self.position(pan)
                    observing = (
                        self.observation_waiter and not self.observation_waiter.done()
                    )
                    deciding = self.goal and not self.pending and now >= next_image_ns
                    if observing or deciding:
                        frame = self.packet(sequence, "camera_source", "rgb8", now)
                        pixels = self.engine.render(
                            self.camera.width,
                            self.camera.height,
                            self.camera.camera_name,
                        )
                        frame.image.width = self.camera.width
                        frame.image.height = self.camera.height
                        frame.image.channels = 3
                        frame.image.encoding = "rgb8"
                        frame.image.data = pixels.tobytes()
                        if deciding:
                            self.frame(session, generation, frame)
                            next_image_ns = now + 500_000_000
                        else:
                            self.offer_observation(frame)
                    await asyncio.sleep(0.01)
            finally:
                self.session = None


def simulation_chat(config):
    if (
        config.general.operation_mode != General.MODE_SIMULATION
        or config.HasField("robot")
        or config.simulation.backend != simulation_pb2.SIM_BACKEND_MUJOCO
        or config.simulation.mode != simulation_pb2.MODE_OFFSCREEN
    ):
        raise ValueError("Select a hardware-free offscreen MuJoCo preset")

    @asynccontextmanager
    async def open_simulation():
        settings = simulation_pb2.SimulationConfig()
        settings.CopyFrom(config.simulation)
        settings.model_path = str(repo_root() / settings.model_path)
        engine = MuJoCoEngine(settings)
        try:
            yield SimulationGoalSession(config, engine)
        finally:
            engine.close()

    return GoalChat(open_simulation, config)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--config",
        type=Path,
        default=repo_root()
        / "config/config_preset/example/decisions_tracking_simulation.pbtxt",
    )
    args = parser.parse_args()
    asyncio.run(serve_chat(goals=simulation_chat(load_tracking_config(args.config))))
