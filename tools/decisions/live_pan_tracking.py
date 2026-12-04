import time

from ai.inference.motor_policy import NoCommand
from tools.decisions.pan_command import TargetObservation, verified_pan_tick
from tools.decisions.tracking_replay import TrackingReplay


class LivePanTracking(TrackingReplay):
    def __init__(self, config, trace):
        super().__init__(config, trace)
        if not self.operator_goal:
            raise ValueError("Live pan tracking requires an operator target")
        actuators = [
            action.actuator
            for action in config.robot.actions.single_actions
            if action.HasField("actuator")
            and action.actuator.actuator_name == self.question.joint_name
        ]
        if len(actuators) != 1:
            raise ValueError(
                "Live tracking requires one actuator for the tracking joint"
            )
        self.actuator = actuators[0]
        self.now = time.monotonic_ns
        self._request = None
        self._next_sample_ns = 0

    def set_target(self, target):
        revision = self.goal_revision
        super().set_target(target)
        if self.goal_revision != revision:
            self._request = None
            self._next_sample_ns = 0

    def sample_frame(self, session, generation, packet):
        now = self.now()
        if self.pending or now < self._next_sample_ns:
            return False
        self._request = super().frame(session, generation, packet)
        if self._request is not None:
            self._next_sample_ns = now + 500_000_000
        return True

    def pan_tick(self, result, locate, latest_feedback):
        request = self._request
        if (
            request is None
            or request.id != result.request_id
            or isinstance(result.outcome, NoCommand)
            or result.expires_monotonic_ns is None
            or self.now() >= result.expires_monotonic_ns
        ):
            return None
        frame, target = request.evidence
        centers = locate(target.payload, frame.payload)
        observation = TargetObservation(request.id, frame.id, target.id, centers)
        latest = latest_feedback()
        return verified_pan_tick(
            self.settings,
            self.actuator,
            request,
            result,
            observation,
            latest,
            self.now(),
        )
