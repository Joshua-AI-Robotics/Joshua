import math

from robot.action.proto.action_pb2 import MOTOR_STS3215

from ai.inference.motor_policy import (
    ChoiceAnswer,
    NoCommand,
    bind_question,
    map_answer,
    sample_ids,
)
from ai.inference.proto.motor_policy_pb2 import MotorPolicy


def tracking_actuator(config, joint_name):
    actuators = [
        action.actuator
        for action in config.robot.actions.single_actions
        if action.HasField("actuator") and action.actuator.actuator_name == joint_name
    ]
    if len(actuators) != 1:
        raise ValueError("Pan tracking requires one actuator for the tracking joint")
    return actuators[0]


def configured_pan_range(config, question):
    if not config.HasField("robot"):
        return None
    actuator = tracking_actuator(config, question.joint_name)
    calibration = question.tracking.calibration
    if actuator.motor_type != MOTOR_STS3215:
        raise ValueError("The physical camera head requires an STS3215 pan actuator")
    if (
        calibration.native_unit != "sts3215_tick"
        or not calibration.HasField("zero")
        or not math.isfinite(calibration.radians_per_unit)
        or not calibration.radians_per_unit
    ):
        raise ValueError("A physical pan requires a calibrated STS3215 encoder")
    bounds = (actuator.operational_lower_limit, actuator.operational_upper_limit)
    return tuple(
        sorted(
            (tick - calibration.zero) * calibration.radians_per_unit for tick in bounds
        )
    )


def verified_pan_tick(
    settings, actuator, request, result, latest, now_ns
) -> int | None:
    if (
        result.request_id != request.id
        or result.samples != sample_ids(request)
        or result.expires_monotonic_ns is None
        or now_ns >= result.expires_monotonic_ns
        or result.choice is None
        or isinstance(result.outcome, NoCommand)
    ):
        return None
    question = bind_question(settings.policy, request)
    if isinstance(question, NoCommand) or not question.HasField("operator_goal"):
        return None
    expected = map_answer(
        settings.policy,
        request,
        question,
        ChoiceAnswer(request.id, question.id, result.choice),
        latest=latest,
        now_ns=now_ns,
        max_age_ns=settings.max_receipt_age_ms * 1_000_000,
    )
    if isinstance(expected, NoCommand) or result.outcome != expected:
        return None
    joint = next(
        j for j in settings.policy.requirements.joints if j.name == question.joint_name
    )
    cal = question.tracking.calibration
    if (
        actuator.motor_type != MOTOR_STS3215
        or actuator.actuator_name != joint.name
        or joint.mode != MotorPolicy.Joint.ABSOLUTE_POSITION
        or joint.unit != MotorPolicy.Joint.RADIANS
        or cal.native_unit != "sts3215_tick"
        or not cal.HasField("zero")
        or not math.isfinite(cal.radians_per_unit)
        or cal.radians_per_unit == 0
    ):
        return None
    return position_tick(actuator, joint, cal, expected.position)


def position_tick(actuator, joint, cal, position):
    native = cal.zero + position / cal.radians_per_unit
    if not 0 <= native <= 4095:
        return None
    tick = round(native)
    if not actuator.operational_lower_limit <= tick <= actuator.operational_upper_limit:
        return None
    angle = (tick - cal.zero) * cal.radians_per_unit
    if not joint.minimum <= angle <= joint.maximum:
        return None
    return tick


async def stop_pan(session, stop_actuator):
    try:
        session.stop()
    finally:
        reply = await stop_actuator()
        if not reply.success:
            raise RuntimeError(f"Pan stop failed: {reply.message}")
