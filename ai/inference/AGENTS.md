# Inference engine

Follow the repository [instructions](../../AGENTS.md) and applicable ancestor
`AGENTS.md` files before changing or running this subsystem.

This package defines the shared AI contracts and hosts numeric and named
actions on ROS 2.
Concrete providers live under [models](../models/). See the
[registration workflow](../AGENTS.md#adding-a-model) and
[provider contracts](../models/AGENTS.md#adapter-contract).

## Architecture

### Agents and goals

An application offers routes to `select_capability(agent, request)`. An
`Agent` implements asynchronous `decide(AgentRequest) -> AgentDecision`.
It receives a copy of the available routes, conversation, capabilities and
`GoalFeedback`. Selection rejects unknown routes and invalid confidence.
Only `set_goal` and `act_once` may supply a replacement instruction.
Providers report routing failures with `AgentError`. The application enforces
the confidence threshold and decides whether to admit the result. The agent
has no command sink.

For each independent skill supply a factory returning an async context
manager to `GoalController`. The controller opens it on demand, starts one
`Skill.run` task and reuses it for observation and goal changes. Call
`activate(Goal(...))` for a goal, `observe()` for the next observation,
`feedback()` for state, revision and outcome, and `stop()` to clear a goal.
An optional `Goal.capability` selects a skill-specific behavior. Only skills
that accept that keyword should be offered the corresponding route. The skill
owns its revision and must invalidate pending actions on a change of capability,
retarget or stop. A worker that fails during startup propagates its error to the
caller. Await `close()` to cancel the task and release the context even if
resetting the goal fails.

Both `stop()` and `close()` invalidate pending admissions for `activate()` and
`observe()`. A fresh request can reopen the skill once the previous context
has exited. A normal end of input preserves completion or clarification in
feedback. A worker failure, including a timeout, takes precedence over both
outcomes and remains `failed` after shutdown.

For asynchronous planning, capture `stop_generation` before requesting a
decision and discard a proposed goal if it changed while awaiting the agent.
A caller can use feedback for its next decision without MCP or a model SDK.

### Policy execution

Each ROS 2 `InferenceHost` selects one model by node ID and creates one
`PolicyRuntime` for its adapter. The runtime validates and initializes the
adapter, reads its spec, and closes it even after partial initialization.

An action policy maps observations to actions. The adapter determines how
an action is represented and how many steps each prediction covers.

| Representation | One step | Multiple steps |
| --- | --- | --- |
| Numeric | A single-step action is one batch of scalar commands, possibly for several joints. | An `ActionSequence` (action chunk) contains one batch per tick. |
| Named | A discrete choice selects a configured outcome. | Sequences of named actions are unsupported. |

A `NamedActionPolicy` maps labels to absolute positions, position deltas or
no command. For example, the gripper fixture maps `close` to a step of
−0.125 rad from the measured position and `hold` to no command.

- Numeric policies use `start()`, `submit(observation)`, optional `tick()`
  and `close()`. The host owns ROS subscriptions, decoding, timers, unit
  conversion and publication. An invalid index, nonfinite value or normalized
  value outside [-1, 1] rejects the batch before publication.
- For a `ChoicePolicyAdapter`, pass `choice_inputs` to the host. Supply one
  `PacketInput(receive, qos)` per configured subscription in preset order.
  The host decodes `UInt8MultiArray` messages as `PerceptionPacket` and preserves
  sample identity and timestamps. An explicitly bound choice model may omit
  the node ID if the match is unique. The host checks the adapter's spec
  before opening its predictor. Choice sessions require `EVENT` mode.
  Each bound packet counts as one subscription. The skill supplies the
  command sink, so the host provides zero scalar publishers in this mode.
- Once sources are known, the skill opens `async with host.runtime.session(...)`
  on the same event loop as its packet callbacks. Session entry starts the
  adapter. The runtime maps each predicted label against its own snapshot of
  the policy and checks feedback before calling the skill's command sink.
  Shutdown cancels pending predictions. Exit the session to finish cleanup
  before destroying the host. The default ROS entry point rejects unbound choices.

## Key files

| File | Role |
| --- | --- |
| `host_main.py` | Set up ROS imports and run `InferenceHost` in Bazel Python |
| `agent.py` | Offered routes, decisions, goals and structured feedback |
| `goals.py` | Skill protocol, admission and cancellation |
| `runtime.py` | Policy lifecycle, action sequences and named actions |
| `named_action_policy.py` | Evidence validation and choice-to-command mapping |
| `policy_session.py` | Asynchronous scheduling, deadlines and receipts |
| `host.py` | `InferenceHost` node |
| `manifest.py` | Load `model.textproto`, resolve workspace paths |
| `adapter.py` | `InferenceAdapter` base class |
| `types.py` | `Observation`, `ActionCommand`; re-exports proto enums |
| `observation_codec.py` | ROS message → canonical payloads |
| `proto/inference.proto` | `ChannelRole`, `TriggerMode`, `AdapterSpec` |
| `proto/model_manifest.proto` | `ModelManifest` (model identity and entrypoint) |

## Trigger modes

- `EVENT` — numeric adapters receive `on_observation` for each decoded message.
  For choices, the skill submits a request when its trigger sample is ready.
- `TICK` — the host advances the runtime at `AdapterSpec.tick_hz`.

A tick-driven adapter can return an `ActionSequence` of nonempty command
batches. The runtime checks all steps up front and consumes one per tick.
A sequence produced on a tick begins on that tick. A new batch or sequence
replaces pending steps. Returning `None` leaves them queued. The runtime skips
`on_tick` while consuming the queue. Use `cancel_pending()` to discard it.
`expires_monotonic_ns` is an absolute local watchdog deadline from
`time.monotonic_ns()`. It prevents stale queued steps from running after
RobotTime pauses or jumps. It never replaces source timestamps or sets the
control rate.

Run the provider-independent and ROS checks inside a Docker development shell.

```bash
bazel test //ai/inference:agent_test //ai/inference:runtime_test //ai/inference:host_startup_test
```

## Named action replay

Replay reads [`ai.action_policy.named`](../../config/proto/ai.proto). Its
[`NamedActionPolicy`](proto/named_action_policy.proto) maps each answer to a
joint command or a no-command outcome. The
[rotary-gripper test fixture](testdata/rotary_gripper.pbtxt) supplies the mapping.
The test collects commands in memory.

Run the replay and configuration checks in a Docker dev shell.

```bash
bazel test //ai/inference:named_action_policy_test //config:validation_test
```

## Asynchronous named action sessions

A session runs on one asyncio loop with one active evaluation and one replaceable
pending request. A new trigger sample may wait while the previous result is still
admissible. Bind each logical input to a source and sample generation at explicit
start. Stop before changing bindings. Start returns a new request generation.
Use a distinct run identity when creating a new session. Supply the identity of
the validated config used to create its adapter.

Stamp each sample at original host receipt with `time.monotonic_ns()`. This
local clock bounds elapsed network wait and queue time even if RobotTime pauses
or jumps. It measures receipt age only. Source/acquisition timestamps retain
their own domain. Submit, stop, recording and command admission share the owning
loop. Admitted results carry their local monotonic expiry through the sink call.
The record and sink callbacks must be synchronous and nonblocking. An external
source should marshal its updates onto that loop. The control owner handles ROS
hardware binding and physical stop.

The recorder receives one terminal `result` per submission. For a candidate
command, `evaluated` precedes the final checks for cancellation and expiry.
A recorder that needs to stop before admission acts on `evaluated`. A completed
sink call emits `dispatched`, followed by the terminal `result`. An expiry or
stop before admission emits its reason in the terminal result. Callback exceptions
stop the session and reach the event loop's exception handler. A recorder failure
before admission yields `recorder_failed`. A throwing sink yields `dispatch_failed`
with unknown command delivery. Once the sink returns, a dispatched-event recorder
failure preserves the accepted command in the terminal result. A recorder that
throws on the terminal result itself may lose that receipt.

The [OpenAI Decisions adapter test](../models/openai_decisions/tests/adapter_test.py) shows
registry construction, an explicit session start, request submission and result
recording. Run the lifecycle and adapter tests in a Docker dev shell.

```bash
bazel test //ai/inference:policy_session_test //ai/models/openai_decisions/...
```

For a question with `tracking` limits, supply a synchronous `latest_feedback`
reader on the session's event loop. The policy checks the skew of the original
samples and reads the current joint sample after a choice succeeds. A step uses
that position only while its source, sequence, unit, receipt age and resulting
joint target satisfy the preset. Missing feedback suppresses motion. Hold,
completion and clarification also require fresh, consistent feedback before
the skill may end or pause a goal.
`max_displacement_rad` bounds movement between capture and reply. Zero
requires unchanged feedback. Only `MODE_SIMULATION` without a `robot` block
may omit the field to accept any displacement during inference.

For a running named policy with one tracking question and a configured
displacement limit, call `PolicyRuntime.set_tracking_thresholds` on its
session event loop with a `TrackingThresholds` value. A changed pair cancels
outstanding requests before updating the session's private settings.
The Decisions predictor reads the confidence threshold at request start.
The caller owns any already dispatched command and must invalidate queued
commands and use the same thresholds for its final feedback check. Closing
the session discards its overrides.

Recorded playback drives elapsed deadlines on the recorded host's
steady-clock timeline. Real-time playback uses local monotonic elapsed time
so cancellation and network deadlines continue if RobotTime pauses.

An `operator_goal` question takes an RGB8 `frame`, JSON `goal`, and measured
joint position. The preset declares bounded increments and no-motion choices
and can describe the physical effect of each. Frame evidence can carry a text
description derived from the same pixels.
A no-motion choice can retain the goal, complete it, or ask for clarification.
The policy checks the sampled joint position against the intersection of
the joint and request limits before binding fixed or directional choices.
Only an accepted sample can establish the goal's initial position.
The policy offers the steps within the current range. The session checks
freshness and any configured displacement limit when the answer arrives.
When `operator_goal.allow_measured_targets` is enabled, the observation
producer may add named absolute positions to one `PolicyRequest`. The policy
binds these choices to that frame, rejects duplicates and invalid ranges,
and preserves the sampled absolute target when newer feedback arrives.
The alternative `operator_goal.directional_tracking` lets a calibrated camera
session supply `tracking_focal_widths` for a centered tracking goal. A configured
focal length must match the request. A simulator can supply its own geometry
when the preset omits the value. The model selects
a horizontal image zone, hold or stop. The central 48–52% calls for hold.
On either side, near, middle and far zones aim 4%, 11% and 25% of the
image width from center respectively. The policy adds the arctangent of the
signed offset divided by the focal length in image widths to the sampled
angle, then clips to joint and operational travel. A blocked direction
maps to no motion. New feedback at or past an endpoint suppresses the
correction. Directional requests reject injected measured targets.
Other framing goals, single-step requests and uncalibrated scripted replay keep
the preset's configured choices. The two modes are mutually exclusive and
both default to off. Custom questions continue to use their configured prompt.

The previous target-location question and its field number 7 are retired.
Migrate tracking presets to `operator_goal` (field 8), full goal evidence,
and action choices. The replay CLI accepts `--goal` and receipts identify
the goal and revision used for the frame.
