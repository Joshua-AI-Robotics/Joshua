import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
from google.protobuf import text_format
from PIL import Image

from ai.inference.manifest import repo_root
from ai.inference.motor_policy import Rgb8
from config.proto.config_pb2 import Config
from tools.decisions.reference_pan_replay import replay
from tools.decisions.reference_target import ReferenceTarget


class ReferencePanReplayTest(unittest.TestCase):
    def setUp(self):
        root = repo_root()
        self.config = text_format.Parse(
            (
                root / "config/config_preset/example/decisions_tracking_replay.pbtxt"
            ).read_text(),
            Config(),
        )
        bus = text_format.Parse(
            (root / "tools/decisions/testdata/pan_bus.pbtxt").read_text(), Config()
        )
        self.actuator = bus.robot.actions.single_actions[0].actuator

    def test_proposals_need_a_unique_matching_target_in_the_same_goal(self):
        patch = np.random.default_rng(13).integers(
            0, 256, size=(16, 16, 3), dtype=np.uint8
        )
        patch = Image.fromarray(patch).resize((64, 64), Image.Resampling.NEAREST)
        digest = hashlib.sha256(
            self.config.SerializeToString(deterministic=True)
        ).hexdigest()
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            rows = []
            positions = [
                [48],
                [],
                [8],
                [80],
                [8, 88],
                [48],
                [8],
                [8],
                [8],
                [8],
                [8],
                [8],
            ]
            for seq, offsets in enumerate(positions, start=1):
                frame = Image.new("RGB", (160, 96), "gray")
                for x in offsets:
                    frame.paste(patch, (x, 16))
                frame.save(directory / f"frame-{seq:03}.jpg", quality=95)
                sample = dict(sequence=seq, receipt_ns=seq * 1_000_000)
                feedback = dict(sample, source="encoder", valid=True, position_rad=0.0)
                row = dict(
                    request=dict(run="run", config=digest, generation=1, sequence=seq),
                    clock_id="test-clock",
                    frame=dict(sample, source="camera"),
                    input_feedback=feedback,
                    result_feedback=feedback,
                    target="patterned block",
                    goal_revision=1,
                    outcome="command",
                    command_rad=-0.1,
                    submit_ns=sample["receipt_ns"],
                    result_ns=sample["receipt_ns"] + 10,
                )
                rows.append(row)
            rows[6]["goal_revision"] = 2
            rows[7]["request"]["generation"] = 2
            rows[8]["frame"]["source"] = "other camera"
            rows[9]["outcome"] = "low_confidence"
            rows[10]["result_ns"] += 300_000_000
            rows[11]["target"] = "another block"
            (directory / "receipts.json").write_text(json.dumps(rows))
            results = list(
                replay(directory, 1, (48, 16, 112, 80), self.config, self.actuator)
            )
            self.assertEqual(
                [row["tick"] for row in results], [None, None, 1983] + [None] * 9
            )
            self.assertEqual(len(results[4]["centers_x"]), 2)
            self.assertEqual(results[1]["centers_x"], ())

    def test_untextured_reference(self):
        with self.assertRaises(ValueError):
            ReferenceTarget(Rgb8(64, 64, bytes(64 * 64 * 3)))

    @unittest.skipUnless(
        os.getenv("JOSHUA_BLUE_MUG_RECORDING"), "local camera recording"
    )
    def test_recorded_false_left_and_visible_controls(self):
        directory = Path(os.environ["JOSHUA_BLUE_MUG_RECORDING"])
        results = {
            row["sequence"]: row
            for row in replay(
                directory, 5, (314, 106, 419, 405), self.config, self.actuator
            )
        }
        self.assertEqual(results[41]["outcome"], "command")
        self.assertEqual(results[41]["centers_x"], ())
        for n in range(33, 47):
            self.assertEqual(results[n]["centers_x"], ())
            self.assertIsNone(results[n]["tick"])
        self.assertEqual(results[31]["tick"], 1874)
        self.assertEqual(results[48]["tick"], 2004)
        for n in range(58, 64):
            self.assertEqual(results[n]["outcome"], "inactive")
            self.assertIsNone(results[n]["tick"])


if __name__ == "__main__":
    unittest.main()
