import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock

from ai.inference.adapter import InferenceAdapter
from ai.inference.named_action_policy import (
    ChoiceAnswer,
    EvidenceSample,
    NoCommand,
    PolicyRequest,
    RequestId,
    SampleId,
)
from ai.inference.proto.named_action_policy_pb2 import NamedActionPolicy
from ai.inference.runtime import ChoicePolicyAdapter, PolicyRuntime, Prediction
from ai.inference.types import ActionCommand, ActionSequence, AdapterSpec, TriggerMode
from config.proto.config_pb2 import Config


class NumericRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.adapter = Mock(spec=InferenceAdapter, publisher_count=2)
        self.adapter.spec.return_value = AdapterSpec(
            trigger_mode=TriggerMode.TICK, tick_hz=20
        )
        self.adapter.on_tick.return_value = None
        self.runtime = PolicyRuntime(self.adapter, clock=lambda: self.now)
        self.runtime.start()
        self.addCleanup(self.runtime.close)

    def queue(self, *values):
        self.adapter.on_observation.return_value = ActionSequence(
            tuple((ActionCommand(0, v), ActionCommand(1, -v)) for v in values),
            expires_monotonic_ns=100,
        )
        self.assertIsNone(self.runtime.submit(None))

    def test_timed_steps_superseded_expired_and_cancelled(self):
        self.queue(1, 2)
        self.assertEqual(
            self.runtime.tick(), (ActionCommand(0, 1), ActionCommand(1, -1))
        )
        self.queue(3, 4)
        self.assertEqual(self.runtime.tick()[0].value, 3)
        self.now = 100
        self.assertIsNone(self.runtime.tick())
        self.now = 0
        self.queue(5)
        self.runtime.cancel_pending()
        self.assertIsNone(self.runtime.tick())
        self.queue(6)
        self.runtime.close()
        with self.assertRaises(RuntimeError):
            self.runtime.tick()
        self.runtime.close()
        self.adapter.close.assert_called_once()

    def test_bad_future_step_clears_old_sequence_before_dispatch(self):
        self.queue(1)
        with self.assertRaises(ValueError):
            self.queue(2, float("nan"))
        self.assertIsNone(self.runtime.tick())

    def test_invalid_scalar_batch_rejects_all_steps_and_cancels_queue(self):
        for invalid in (
            ActionCommand(2, 0),
            ActionCommand(0, float("inf")),
            ActionCommand(0, 1.1, normalized=True),
        ):
            self.queue(1)
            self.adapter.on_observation.return_value = [ActionCommand(0, 0), invalid]
            with self.assertRaises(ValueError):
                self.runtime.submit(None)
            self.assertIsNone(self.runtime.tick())

    def test_single_step_replaces_a_sequence_with_one_multi_joint_batch(self):
        self.queue(1, 2)
        step = [ActionCommand(0, 0.2), ActionCommand(1, -0.3)]
        self.adapter.on_observation.return_value = step
        self.assertEqual(self.runtime.submit(None), step)
        self.assertIsNone(self.runtime.tick())
        self.adapter.on_tick.assert_called_once_with()

    def test_single_batch_and_tick_generated_sequence(self):
        batch = [ActionCommand(0, 0.2)]
        self.adapter.on_observation.return_value = batch
        self.assertEqual(self.runtime.submit(None), batch)
        self.adapter.on_tick.return_value = ActionSequence(
            (tuple(batch), tuple(batch)), 100
        )
        self.assertEqual(self.runtime.tick(), tuple(batch))
        self.assertEqual(self.runtime.tick(), tuple(batch))
        self.adapter.on_tick.assert_called_once()
        self.adapter.spec.return_value.trigger_mode = TriggerMode.EVENT
        with self.assertRaises(ValueError):
            self.queue(1)


class LocalPolicy(ChoicePolicyAdapter):
    @property
    def settings(self):
        return self.options

    @asynccontextmanager
    async def predictor(self, settings, client):
        async def predict(request, question):
            question.choices[0].position = 0.95
            settings.policy.questions[0].choices[0].position = 0.95
            return Prediction(ChoiceAnswer(request.id, question.id, self.label), {})

        yield predict


class NamedRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_provider_can_select_but_cannot_rewrite_the_command(self):
        config = Config()
        adapter = LocalPolicy(config.ai.models.single_models.add(), config)
        policy = NamedActionPolicy()
        policy.requirements.version = 1
        policy.requirements.evidence.add(
            name="input", kind=NamedActionPolicy.Evidence.TEXT
        )
        policy.requirements.joints.add(
            name="lift", unit=NamedActionPolicy.Joint.RADIANS, minimum=0, maximum=1
        )
        question = policy.questions.add(
            id="choose", inputs=["input"], joint_name="lift"
        )
        question.choices.add(label="up", position=0.4)
        question.choices.add(label="wait").no_command.SetInParent()
        adapter.options = SimpleNamespace(
            policy=policy, deadline_ms=200, max_receipt_age_ms=200
        )
        results = asyncio.Queue()
        commands = []
        runtime = PolicyRuntime(adapter, clock=lambda: 10)

        def record(event):
            if event.phase == "result":
                results.put_nowait(event.evaluation.result.outcome)

        async with runtime.session(
            run="r", config_id="c", record=record, sink=commands.append
        ) as session:
            generation = session.start(
                trigger="input", sources={"input": ("sensor", 0)}
            )
            for seq, label in enumerate(("up", "not_allowed", "wait"), 1):
                adapter.label = label
                session.submit(
                    PolicyRequest(
                        1,
                        RequestId("r", "c", generation, seq),
                        "choose",
                        (
                            EvidenceSample(
                                "input", SampleId("sensor", 0, seq), "go", 10
                            ),
                        ),
                    )
                )
                outcome = await asyncio.wait_for(results.get(), 1)
                if seq == 1:
                    self.assertAlmostEqual(outcome.position, 0.4)
                else:
                    self.assertEqual(
                        outcome,
                        NoCommand.UNKNOWN_CHOICE if seq == 2 else NoCommand.NO_COMMAND,
                    )
        self.assertEqual(len(commands), 1)


if __name__ == "__main__":
    unittest.main()
