import json
import unittest

from ai.inference.manifest import repo_root
from config.proto.config_pb2 import General
from simulation.mujoco.engine import MuJoCoEngine
from tools.decisions.tracking_replay import load_tracking_config, run_demo


class TrackingSimulationTest(unittest.IsolatedAsyncioTestCase):
    async def test_left_decision_pans_camera_toward_mug(self):
        root = repo_root()
        config = load_tracking_config(
            root / "config/config_preset/example/decisions_tracking_simulation.pbtxt"
        )
        self.assertEqual(config.general.operation_mode, General.MODE_SIMULATION)
        self.assertFalse(config.HasField("robot"))
        engine = MuJoCoEngine(config.simulation)
        self.addCleanup(engine.close)
        (model,) = config.ai.models.single_models
        (question,) = model.decisions_config.policy.questions
        joint = question.joint_name
        camera = engine.data.camera(config.simulation.offscreen.camera_name)
        mug = engine.data.body("red_mug")

        def horizontal_offset():
            relative = camera.xmat.reshape(3, 3).T @ (mug.xpos - camera.xpos)
            return relative[0] / -relative[2]

        initial = horizontal_offset()
        self.assertLess(initial, 0)
        trace = json.loads((root / "tools/decisions/tracking_trace.json").read_text())
        trace["target"] = "red mug"
        trace["events"] = trace["events"][:4]
        for event in trace["events"]:
            if event["kind"] == "position":
                event["packet"]["position"]["position"] = engine.get_qpos(joint)
        (decision,) = await run_demo(config, trace, live=False)
        (actuator,) = [
            i
            for i, (joint_id, _) in enumerate(engine.model.actuator_trnid)
            if joint_id == engine.model.joint(joint).id
        ]
        engine.set_ctrl(actuator, decision["command_rad"])
        engine.step(round(0.5 / engine.timestep))
        self.assertLess(engine.get_qpos(joint), 0)
        self.assertLess(abs(horizontal_offset()), abs(initial))


if __name__ == "__main__":
    unittest.main()
