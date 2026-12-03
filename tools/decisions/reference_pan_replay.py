import argparse
import hashlib
import json
from pathlib import Path

from google.protobuf import text_format
from PIL import Image
from robot.action.proto.action_packet_pb2 import JointCommand

from ai.inference.manifest import repo_root
from ai.inference.motor_policy import (
    EvidenceSample,
    MeasuredPosition,
    PolicyRequest,
    PolicyResult,
    RequestId,
    Rgb8,
    SampleId,
    sample_ids,
)
from ai.inference.proto.motor_policy_pb2 import MotorPolicy
from config.proto.config_pb2 import Config
from tools.decisions.pan_command import TargetObservation, verified_pan_tick
from tools.decisions.reference_target import ReferenceTarget


def _image(directory, sequence, box=None):
    with Image.open(directory / f"frame-{sequence:03}.jpg") as image:
        if box is not None:
            left, top, right, bottom = box
            if not (
                0 <= left < right <= image.width and 0 <= top < bottom <= image.height
            ):
                raise ValueError("Reference crop is outside the selected frame")
            image = image.crop(box)
        image = image.convert("RGB")
        return Rgb8(image.width, image.height, image.tobytes())


def _id(sample):
    return SampleId(sample["source"], 0, sample["sequence"])


def _position(record, joint):
    if record and record["valid"]:
        return MeasuredPosition(
            joint,
            _id(record),
            record["position_rad"],
            MotorPolicy.Joint.RADIANS,
            record["receipt_ns"],
        )
    return None


def _goal(row):
    request = row["request"]
    return (
        request["run"],
        request["config"],
        request["generation"],
        row["clock_id"],
        row["frame"]["source"],
        row["goal_revision"],
        row["target"],
    )


def _check_command(row, settings, actuator, identity, frame, centers):
    (question,) = settings.policy.questions
    measured = _position(row["input_feedback"], question.joint_name)
    if measured is None or row["command_rad"] is None:
        return None
    target = EvidenceSample(
        "target",
        SampleId("operator", 0, identity.sequence),
        row["target"],
        frame.received_monotonic_ns,
    )
    request = PolicyRequest(
        settings.policy.requirements.version,
        identity,
        question.id,
        (frame, target),
        measured,
    )
    age = settings.max_receipt_age_ms * 1_000_000
    expires = min(
        row["submit_ns"] + settings.deadline_ms * 1_000_000,
        frame.received_monotonic_ns + age,
        measured.received_monotonic_ns + age,
    )
    command = JointCommand(
        joint_name=question.joint_name,
        position=row["command_rad"],
        position_encoding=JointCommand.POSITION_SI,
    )
    result = PolicyResult(identity, sample_ids(request), command, expires)
    return verified_pan_tick(
        settings,
        actuator,
        request,
        result,
        TargetObservation(identity, frame.id, target.id, centers),
        _position(row["result_feedback"], question.joint_name),
        row["result_ns"],
    )


def replay(directory, reference_sequence, crop, config, actuator):
    rows = json.loads((directory / "receipts.json").read_text())
    (reference,) = [
        row for row in rows if row["request"]["sequence"] == reference_sequence
    ]
    digest = hashlib.sha256(config.SerializeToString(deterministic=True)).hexdigest()
    if reference["request"]["config"] != digest or not reference["target"]:
        raise ValueError("Reference requires an active goal and its recorded preset")
    matcher = ReferenceTarget(_image(directory, reference_sequence, crop))
    (model,) = config.ai.models.single_models
    for row in rows:
        identity = RequestId(**row["request"])
        centers = None
        tick = None
        if identity.sequence > reference_sequence and _goal(row) == _goal(reference):
            frame = EvidenceSample(
                "frame",
                _id(row["frame"]),
                _image(directory, identity.sequence),
                row["frame"]["receipt_ns"],
            )
            centers = matcher.centers(frame.payload)
            if row["outcome"] == "command":
                tick = _check_command(
                    row, model.decisions_config, actuator, identity, frame, centers
                )
        yield {
            "sequence": identity.sequence,
            "outcome": row["outcome"],
            "centers_x": centers,
            "tick": tick,
        }


def main():
    root = repo_root()
    parser = argparse.ArgumentParser(
        description="Check recorded pan proposals against a target crop."
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--reference-sequence", type=int, required=True)
    parser.add_argument(
        "--crop",
        nargs=4,
        type=int,
        required=True,
        metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
    )
    parser.add_argument(
        "--preset",
        type=Path,
        default=root / "config/config_preset/example/decisions_tracking_replay.pbtxt",
    )
    args = parser.parse_args()
    config = text_format.Parse(args.preset.read_text(), Config())
    bus = text_format.Parse(
        (root / "tools/decisions/testdata/pan_bus.pbtxt").read_text(), Config()
    )
    actuator = bus.robot.actions.single_actions[0].actuator
    for result in replay(
        args.directory, args.reference_sequence, args.crop, config, actuator
    ):
        print(json.dumps(result))


if __name__ == "__main__":
    main()
