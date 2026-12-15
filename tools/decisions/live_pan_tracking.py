import time

from ai.inference.motor_policy import NoCommand
from tools.decisions.pan_command import (
    position_tick,
    tracking_actuator,
    verified_pan_tick,
)
from tools.decisions.tracking_replay import TrackingReplay


class LivePanTracking(TrackingReplay):
    def __init__(self, config, trace):
        super().__init__(config, trace)
        if not self.operator_goal:
            raise ValueError("Live pan tracking requires an operator goal")
        self.actuator = tracking_actuator(config, self.question.joint_name)
        self.joint = next(
            j
            for j in self.settings.policy.requirements.joints
            if j.name == self.question.joint_name
        )
        self._previous_delta = 0.0
        self.now = time.monotonic_ns
        self._request = None
        self._next_sample_ns = 0

    def set_goal(self, goal, **kwargs):
        revision = self.goal_revision
        super().set_goal(goal, **kwargs)
        if self.goal_revision != revision:
            self._request = None
            self._next_sample_ns = 0
            self._previous_delta = 0.0

    def record(self, event):
        super().record(event)
        if event.phase == "result":
            row = self.rows[event.request_id.sequence]
            if row.get("goal_revision") == self.goal_revision:
                self._request = None
                self._previous_delta = (
                    row.get("pan_delta_rad", 0.0)
                    if row["outcome"] == "command"
                    else 0.0
                )

    def sample_frame(self, session, generation, packet):
        now = self.now()
        if self.pending or now < self._next_sample_ns:
            return False
        self._request = super().frame(session, generation, packet)
        if self._request is not None:
            self._next_sample_ns = now + self.sample_period_ns
        return True

    def pan_tick(self, result, latest_feedback):
        request = self._request
        if (
            request is None
            or request.id != result.request_id
            or isinstance(result.outcome, NoCommand)
            or result.expires_monotonic_ns is None
            or self.now() >= result.expires_monotonic_ns
        ):
            return None
        latest = latest_feedback()
        tick = verified_pan_tick(
            self.settings,
            self.actuator,
            request,
            result,
            latest,
            self.now(),
        )
        if tick is None or self.single_step:
            return tick
        delta, reversing = self.pan_step(
            result.outcome.position - latest.value, self._previous_delta
        )
        target = latest.value + delta
        if reversing:
            tick = position_tick(
                self.actuator, self.joint, self.question.tracking.calibration, target
            )
        if tick is not None:
            self.rows[request.id.sequence].update(
                pan_target_rad=target, pan_delta_rad=delta
            )
        return tick
