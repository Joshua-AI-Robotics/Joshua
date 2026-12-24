import math
from functools import partial

from ai.inference.named_action_policy import bind_question
from ai.inference.proto.named_action_policy_pb2 import NamedActionPolicy


def pan_instructions(directional):
    if directional:
        return (
            "Locate the subject specified by the operator in this image. "
            "Choose the horizontal zone containing the center of its main body, "
            "excluding handles. Measure x from 0% at the left edge to 100% at "
            "the right edge. Hold if centered, missing, clipped or ambiguous. "
            "Keep tracking active when the subject disappears."
        )
    return (
        "For centering, align the requested subject's main body centerline "
        "with the frame center. Hold when missing or ambiguous. For other "
        "goals, select the action that best fulfills the instruction."
    )


def pan_choices(origin, focal, lower, upper):
    bound = NamedActionPolicy.Question()
    for label, start, end, center in (
        ("far_left", 0, 32, 25),
        ("pan_left", 32, 43, 39),
        ("near_left", 43, 48, 46),
        ("near_right", 52, 57, 54),
        ("pan_right", 57, 68, 61),
        ("far_right", 68, 100, 75),
    ):
        choice = bound.choices.add(
            label=label,
            description=f"Subject center at x between {start}% and {end}%.",
        )
        offset = math.atan((center - 50) / (100 * focal))
        target = min(upper, max(lower, origin + offset))
        if target == origin:
            choice.no_command.SetInParent()
        else:
            choice.position = target
    bound.choices.add(
        label="hold",
        description="Center at x from 48% to 52%, missing, clipped or ambiguous.",
    ).no_command.SetInParent()
    bound.choices.add(
        label="stop",
        description=(
            "End the goal if the operator requests a stop or a one-time task "
            "is complete."
        ),
    ).no_command.goal_effect = NamedActionPolicy.NoCommand.COMPLETE_GOAL
    return bound.choices


bind_pan_question = partial(bind_question, directional_choices=pan_choices)
