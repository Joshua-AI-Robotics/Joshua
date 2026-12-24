import asyncio
import copy
import math
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass

from ai.inference.named_action_policy import NoCommand
from demos.decisions_tracking.hardware.pan_command import (
    configured_pan_range,
    tracking_action,
    verified_pan_tick,
)
from demos.decisions_tracking.pan_tracking import PanTracking
from demos.decisions_tracking.sample_validation import (
    require_same_clock,
    validate_sample,
)


@dataclass(frozen=True)
class TrackingThresholds:
    min_confidence: float
    max_displacement_rad: float

    def __post_init__(self):
        if type(self.min_confidence) is not float or not 0 <= self.min_confidence <= 1:
            raise ValueError("min_confidence must be a double in [0, 1]")
        if (
            type(self.max_displacement_rad) is not float
            or not math.isfinite(self.max_displacement_rad)
            or self.max_displacement_rad < 0
        ):
            raise ValueError("max_displacement_rad must be a finite nonnegative double")

    @classmethod
    def from_settings(cls, settings):
        (question,) = settings.policy.questions
        if not question.tracking.HasField("max_displacement_rad"):
            raise ValueError("Live tuning requires a configured displacement limit")
        return cls(settings.min_confidence, question.tracking.max_displacement_rad)

    def apply_to(self, settings):
        (question,) = settings.policy.questions
        settings.min_confidence = self.min_confidence
        question.tracking.max_displacement_rad = self.max_displacement_rad


class LivePanTracking(PanTracking):
    def __init__(self, config, trace, *, runtime=None):
        super().__init__(config, trace, runtime=runtime)
        if not self.operator_goal:
            raise ValueError("Live pan tracking requires an operator goal")
        self.actuator = tracking_action(config, self.question.joint_name).actuator
        self.action_range_rad = configured_pan_range(
            self.actuator, self.question.tracking.calibration
        )
        self._history = deque(maxlen=256)
        self._reset_motion()

    def _reset_motion(self):
        self._request = None
        self._next_sample_ns = 0

    def set_goal(self, goal, **kwargs):
        revision = self.goal_revision
        super().set_goal(goal, **kwargs)
        if self.goal_revision != revision:
            self._reset_motion()

    def record(self, event):
        super().record(event)
        if event.phase == "result":
            row = self.rows[event.request_id.sequence]
            if row.get("goal_revision") == self.goal_revision:
                self._request = None

    def check_segment(self, kind, meta):
        segment = self.segment
        super().check_segment(kind, meta)
        if segment != self.segment:
            self._history.clear()
            self._reset_motion()

    def position(self, packet):
        validate_sample(packet, "position", self.question.joint_name)
        meta = packet.sample_metadata
        require_same_clock(self.trace["host_clock_id"], meta.host_clock_id)
        if meta.source_instance_id != self.trace["joint_source"]:
            raise ValueError("Encoder source changed during tracking")
        self.check_segment("position", meta)
        if meta.host_receipt_steady_ns < self.segment_start_ns:
            return
        previous = self.joint_record
        super().position(packet)
        if self.joint_record is previous:
            return
        self._history.append((self.latest, self.joint_record))
        cutoff = (
            meta.host_receipt_steady_ns - self.settings.max_receipt_age_ms * 1_000_000
        )
        while self._history and self._history[0][1]["receipt_ns"] <= cutoff:
            self._history.popleft()

    def sample_frame(self, session, generation, packet):
        validate_sample(packet, "image", self.input_name)
        meta = packet.sample_metadata
        require_same_clock(self.trace["host_clock_id"], meta.host_clock_id)
        if meta.source_instance_id != self.trace["camera_source"]:
            raise ValueError("Camera source changed during tracking")
        self.check_segment("frame", meta)
        if not self.goal:
            self.offer_observation(packet)
            return False
        now = self.now()
        if self.pending or now < self._next_sample_ns or self.latest is None:
            return False
        stamp = meta.host_receipt_steady_ns
        age = self.settings.max_receipt_age_ms * 1_000_000
        if not meta.measurement_valid or not 0 <= now - stamp < age:
            return False
        measured, reference = min(
            self._history, key=lambda pair: abs(pair[1]["receipt_ns"] - stamp)
        )
        if (
            measured is None
            or not 0 <= now - reference["receipt_ns"] < age
            or min(stamp, reference["receipt_ns"]) < self.segment_start_ns
            or abs(reference["receipt_ns"] - stamp)
            > self.question.tracking.max_sample_skew_ms * 1_000_000
        ):
            return False
        request = super().frame(
            session, generation, packet, feedback=(measured, reference)
        )
        if request is None or request.id.sequence not in self.pending:
            return False
        self._request = request
        self._next_sample_ns = now + self.sample_period_ns
        return True

    def pan_tick(self, result, latest_feedback, *, on_hold=None):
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
            on_hold=on_hold,
        )
        if tick is not None and not self.single_step:
            target = result.outcome.position
            self.rows[request.id.sequence].update(
                pan_target_rad=target, pan_delta_rad=target - latest.value
            )
        return tick


class LivePanBridge(LivePanTracking):
    _arrival_tolerance_ticks = 6

    def __init__(self, config, trace, motor, *, stopping=None, runtime=None):
        if runtime is None:
            config = copy.deepcopy(config)
        super().__init__(config, trace, runtime=runtime)
        self.motor = motor
        self._initial_thresholds = self.thresholds
        self._stopping = stopping
        self._feedback = asyncio.Event()
        self._encoder_fault = False
        self._receipt = None
        self._hold = False
        timeout_ms = self.actuator.control_policy.command_timeout_ms or 1000
        self._idle_ns = timeout_ms * 1_000_000 * 4 // 5

    @property
    def thresholds(self):
        return TrackingThresholds.from_settings(self.settings)

    @asynccontextmanager
    async def open_policy(self, client, *, schedule_at=None):
        def configure(settings, provider):
            limits = self.thresholds
            limits.apply_to(settings)
            provider.min_confidence = limits.min_confidence

        async with super().open_policy(
            client, schedule_at=schedule_at, configure=configure
        ) as session:
            try:
                yield session
            finally:
                self._initial_thresholds.apply_to(self.settings)
                self._reject_queued()

    def set_thresholds(self, thresholds: TrackingThresholds):
        if not isinstance(thresholds, TrackingThresholds):
            raise TypeError("Expected tracking thresholds")
        if thresholds == self.thresholds:
            return
        if self._request is not None:
            row = self.rows[self._request.id.sequence]
            if row["command_rad"] is None:
                row["thresholds_changed"] = True
        if self.session is not None:
            self.session.cancel_pending()
        thresholds.apply_to(self.settings)
        self._request = None
        self._reject_queued()
        self._feedback.set()

    def _reject_queued(self):
        if self._receipt is not None:
            event, self._receipt = self._receipt, None
            self.rows[event.request_id.sequence]["motor_status"] = "rejected"
            super().record(event)

    def position(self, packet):
        valid = False
        try:
            super().position(packet)
            valid = self.latest is not None
        finally:
            if not valid:
                self._encoder_fault = True
            self._feedback.set()

    def set_goal(self, goal, **kwargs):
        super().set_goal(goal, **kwargs)
        self._feedback.set()

    def receive_frame(self, packet):
        if self.session is None:
            return False
        segment = self.segment
        count = len(self.rows)
        accepted = self.sample_frame(self.session, self.generation, packet)
        if len(self.rows) > count:
            self.rows[count + 1]["thresholds"] = asdict(self.thresholds)
        if self.segment != segment:
            self._feedback.set()
        return accepted

    def dispatch(self, result):
        row = self.rows[result.request_id.sequence]
        row["motor_status"] = "queued"

    def record(self, event):
        row = self.rows[event.request_id.sequence]
        if event.phase == "result" and row.get("motor_status") == "queued":
            self._receipt = event
            self._feedback.set()
            return
        if (
            event.phase == "result"
            and event.evaluation.result.outcome == NoCommand.NO_COMMAND
        ):
            self._hold = True
            self._feedback.set()
        super().record(event)

    async def _wait_for_feedback(self, timeout_ns):
        waiter = asyncio.create_task(self._feedback.wait())
        try:
            done, _ = await asyncio.wait((waiter,), timeout=timeout_ns / 1e9)
            if not done:
                raise asyncio.TimeoutError()
        finally:
            waiter.cancel()

    def _encoder_ticks(self):
        cal = self.question.tracking.calibration
        return round(cal.zero + self.latest.value / cal.radians_per_unit)

    def _motion_tick(self, result):
        if self._stopping is not None and self._stopping():
            return None

        def hold():
            self.rows[result.request_id.sequence]["motor_status"] = "target_passed"
            self._hold = True

        tick = self.pan_tick(result, self.completion_feedback, on_hold=hold)
        if tick is None or not self.directional:
            return tick
        position = self._encoder_ticks()
        if abs(position - tick) > self._arrival_tolerance_ticks:
            return tick
        at_limit = tick in (
            self.actuator.operational_lower_limit,
            self.actuator.operational_upper_limit,
        )
        self.rows[result.request_id.sequence].update(
            motor_status="at_travel_limit" if at_limit else "within_tolerance",
            from_ticks=position,
            target_tick=tick,
        )
        self._hold = True
        return None

    def _enabled_feedback(self, now):
        sample = self.latest
        age_ns = self.settings.max_receipt_age_ms * 1_000_000
        if (
            self._encoder_fault
            or sample is None
            or not 0 <= now - sample.received_monotonic_ns < age_ns
        ):
            raise RuntimeError("Pan feedback invalid while enabled")
        return sample

    async def _confirm_position(self, result, tick):
        enabled_ns = self.now()
        self.rows[result.request_id.sequence]["enabled_ns"] = enabled_ns
        while self._request is not None and self._request.id == result.request_id:
            now = self.now()
            remaining = (
                min(result.expires_monotonic_ns, enabled_ns + self._idle_ns) - now
            )
            if remaining <= 0:
                return False
            if self._enabled_feedback(now).received_monotonic_ns > enabled_ns:
                return self._motion_tick(result) == tick
            self._feedback.clear()
            try:
                await self._wait_for_feedback(remaining)
            except asyncio.TimeoutError:
                return False
        return False

    def _publish(self, event, tick):
        result = event.evaluation.result
        row = self.rows[result.request_id.sequence]
        origin = self._encoder_ticks()
        self.motor.publish(tick)
        sent = self.now()
        row.update(
            command_rad=result.outcome.position,
            published_tick=tick,
            from_ticks=origin,
            sent_ns=sent,
            motor_status="moving",
            frame_to_send_ms=(sent - row["frame"]["receipt_ns"]) / 1e6,
        )
        if not self.single_step:
            super().record(event)
        return row

    def _motion_deadline(self, row, progress_ns):
        speed = self.actuator.sts3215_config.move_speed
        duration = abs(row["published_tick"] - row["from_ticks"]) / speed
        return min(
            row["sent_ns"] + self._idle_ns,
            progress_ns + 920_000_000,
            row["sent_ns"] + max(0.92, duration + 0.25) * 1e9,
        )

    def _check_arrival(self, row, progress_ns):
        sample = self.latest
        if sample.received_monotonic_ns >= self._motion_deadline(row, progress_ns):
            raise TimeoutError("Pan target not reached before deadline")
        if sample.received_monotonic_ns <= row["sent_ns"]:
            return
        position = self._encoder_ticks()
        if abs(position - row["from_ticks"]) > 2:
            row.setdefault("motion_ns", sample.received_monotonic_ns)
        if abs(position - row["published_tick"]) <= self._arrival_tolerance_ticks:
            row.update(arrived_ns=sample.received_monotonic_ns, motor_status="reached")

    def _retarget(self, row):
        event, self._receipt = self._receipt, None
        result = event.evaluation.result
        update = self.rows[result.request_id.sequence]
        update["motor_status"] = "rejected"
        try:
            tick = self._motion_tick(result)
            if tick is None or update["goal_revision"] != self.goal_revision:
                return row
            moving = row["motor_status"] == "moving"
            if tick == row["published_tick"] and moving:
                update["motor_status"] = "unchanged"
                return row
            replacement = self._publish(event, tick)
            if moving:
                row["motor_status"] = "superseded"
            return replacement
        finally:
            if result.request_id.sequence in self.pending:
                super().record(event)

    async def _track(self, row, segment):
        revision = row["goal_revision"]
        age_ns = self.settings.max_receipt_age_ms * 1_000_000
        progress_ns = row["sent_ns"]
        progress_position = self.latest.value
        tolerance = 2 * abs(self.question.tracking.calibration.radians_per_unit)
        try:
            while revision == self.goal_revision and segment == self.segment:
                self._feedback.clear()
                now = self.now()
                sample = self._enabled_feedback(now)
                if row["motor_status"] == "moving":
                    self._check_arrival(row, progress_ns)
                moving = row["motor_status"] == "moving"
                if (self.single_step and not moving) or (self._hold and moving):
                    return
                self._hold = False
                if not moving:
                    progress_ns = now
                    progress_position = sample.value
                    deadline = row["sent_ns"] + self._idle_ns
                else:
                    if abs(sample.value - progress_position) > tolerance:
                        progress_ns = sample.received_monotonic_ns
                        progress_position = sample.value
                    deadline = self._motion_deadline(row, progress_ns)
                if now >= deadline:
                    if moving:
                        raise TimeoutError("Pan target not reached before deadline")
                    return
                if self._receipt is not None:
                    row = self._retarget(row)
                    continue
                wake = min(deadline, sample.received_monotonic_ns + age_ns)
                try:
                    await self._wait_for_feedback(wake - now)
                except asyncio.TimeoutError:
                    if not moving and wake == deadline:
                        return
                    raise
        except Exception:
            row["motor_status"] = "failed"
            raise
        finally:
            if row["motor_status"] == "moving":
                row["motor_status"] = "failed" if self._encoder_fault else "cancelled"

    async def _move(self, event):
        result = event.evaluation.result
        row = self.rows[result.request_id.sequence]
        revision = row["goal_revision"]
        row["motor_status"] = "rejected"
        segment = self.segment
        release = None
        try:
            tick = self._motion_tick(result)
            if tick is None or revision != self.goal_revision:
                return
            self._hold = False
            self._encoder_fault = False
            release = self.motor.stop
            await self.motor.enable()
            release = self.motor.disable
            if (
                not await self._confirm_position(result, tick)
                or revision != self.goal_revision
                or segment != self.segment
                or self.now() >= result.expires_monotonic_ns
            ):
                return
            self._publish(event, tick)
            await self._track(row, segment)
        except Exception:
            if release is not None:
                release = self.motor.stop
            if row["motor_status"] == "rejected":
                row["motor_status"] = "failed"
            raise
        finally:
            try:
                if release is not None:
                    if self._encoder_fault:
                        release = self.motor.stop
                        if row["motor_status"] == "rejected":
                            row["motor_status"] = "failed"
                    stop = asyncio.create_task(release())
                    try:
                        await asyncio.shield(stop)
                    except asyncio.CancelledError:
                        await stop
                        raise
            finally:
                if result.request_id.sequence in self.pending:
                    super().record(event)

    async def run(self, api):
        async with self.open_policy(api):
            self.segment_start_ns = self.now()
            while True:
                if self._receipt is None:
                    self._feedback.clear()
                    await self._feedback.wait()
                    continue
                event, self._receipt = self._receipt, None
                await self._move(event)
