import argparse
import asyncio
import math
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import mujoco
from robot.perception.proto.perception_packet_pb2 import PerceptionPacket

from ai.inference.manifest import repo_root
from ai.inference.named_action_policy import NoCommand
from config.proto.config_pb2 import General
from demos.decisions_tracking.goal_chat import GoalChat
from demos.decisions_tracking.pan_tracking import PanTracking, load_tracking_config
from simulation.mujoco.engine import MuJoCoEngine
from simulation.proto import simulation_pb2
from tools.mcp.chat_server import serve_chat


class SimulationGoalSession(PanTracking):
    def __init__(self, config, engine):
        super().__init__(
            config,
            dict(
                run=uuid.uuid4().hex,
                start_ns=time.monotonic_ns(),
                host_clock_id="host-steady",
                camera_source="mujoco-camera",
                joint_source="mujoco-joint",
            ),
        )
        self.engine = engine
        self.camera = config.simulation.offscreen
        if self.focal_widths is None:
            fovy = engine.model.camera(self.camera.camera_name).fovy.item()
            self.focal_widths = self.camera.height / (
                2 * self.camera.width * math.tan(math.radians(fovy) / 2)
            )
        self.joint = self.question.joint_name
        joint_id = engine.model.joint(self.joint).id
        (self.actuator,) = [
            index
            for index, (target, _) in enumerate(engine.model.actuator_trnid)
            if target == joint_id
            and engine.model.actuator_trntype[index] == mujoco.mjtTrn.mjTRN_JOINT
        ]
        self.pan_target = None
        self.pan_velocity = 0.0

    def stop_pan(self):
        if self.pan_target is not None:
            self.engine.set_ctrl(self.actuator, self.engine.get_qpos(self.joint))
            self.pan_target = None
            self.pan_velocity = 0.0

    def set_goal(self, goal, **kwargs):
        revision = self.goal_revision
        super().set_goal(goal, **kwargs)
        if revision != self.goal_revision:
            self.stop_pan()

    def record(self, event):
        super().record(event)
        if event.phase == "result" and isinstance(
            event.evaluation.result.outcome, NoCommand
        ):
            self.stop_pan()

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
        row = self.rows[result.request_id.sequence]
        target = row["command_rad"]
        if target is None:
            self.stop_pan()
            return
        if self.single_step:
            self.engine.set_ctrl(self.actuator, target)
            return
        position = self.engine.get_qpos(self.joint)
        delta = target - position
        if self.pan_target is None or delta * self.pan_velocity < 0:
            self.engine.set_ctrl(self.actuator, position)
        self.pan_target = target
        ramp_seconds = self.sample_period_ns / 1e9 / 2
        full_step = max(abs(c.position_delta) for c in self.question.choices)
        self.pan_velocity = max(-full_step, min(full_step, delta)) / ramp_seconds
        row.update(
            pan_target_rad=self.pan_target,
            pan_delta_rad=delta,
            pan_velocity_rad_s=self.pan_velocity,
        )

    def step(self):
        ticks = max(1, round(0.01 / self.engine.timestep))
        if self.pan_target is not None:
            control = self.engine.data.ctrl[self.actuator]
            advance = self.pan_velocity * ticks * self.engine.timestep
            bound = min if advance > 0 else max
            self.engine.set_ctrl(
                self.actuator, bound(control + advance, self.pan_target)
            )
        self.engine.step(ticks)

    async def run(self, api):
        async with self.open_policy(api) as session:
            sequence = 0
            next_image_ns = 0
            try:
                while True:
                    self.step()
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
                            self.frame(session, self.generation, frame)
                            next_image_ns = now + self.sample_period_ns
                        else:
                            self.offer_observation(frame)
                    await asyncio.sleep(0.01)
            finally:
                self.stop_pan()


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
        / "demos/decisions_tracking/config/decisions_tracking_simulation.pbtxt",
    )
    args = parser.parse_args()
    asyncio.run(serve_chat(goals=simulation_chat(load_tracking_config(args.config))))
