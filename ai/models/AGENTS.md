# Models (inference plug-ins)

Follow the repository [instructions](../../AGENTS.md) and applicable ancestor
`AGENTS.md` files before changing or running this subsystem.

One directory per model: config schema, adapter, and manifest. The engine in
[`ai/inference`](../inference) stays model-free.

See [Adding a model](../AGENTS.md#adding-a-model) for registration and testing.

## Optional agents

Implement [Agent](../inference/agent.py) when a provider should choose among
offered capabilities. Return an `AgentDecision` with a route, confidence and
optional provider details. For a goal route the agent may propose an instruction.
The application supplies the agent independently of the policy manifest.
[OpenAIDecisionsAgent](openai_decisions/agent.py) selects a route and leaves
the operator's instruction intact. It includes goal feedback even when the
caller omits capability descriptions. Invalid route choices raise `AgentError`
with reason `invalid_inputs` before any provider call.
The [goal controller](../inference/goals.py) manages
execution after the application admits the result.

## OpenAI Decisions named action adapter

The shared [OpenAI Decisions client](openai_decisions/client.py) takes caller-supplied evidence,
a named question and allowed choices with optional descriptions. It returns the
selection, confidence, per-choice probabilities, provider request ID and token usage. The named action adapter
and Decisions agent both use this function. Each caller applies its own
confidence threshold and interprets the answer. See the
[tracking replay](../../tools/AGENTS.md#camera-head-tracking-replay) for the
camera preset and recorded input format.

Select `OPENAI_DECISIONS` and set the per-instance `openai_decisions_config`
in `SingleModel`.
Its [schema](openai_decisions/openai_decisions_config.proto) owns the fixed-choice policy,
model ID, confidence threshold, freshness, total deadline and attempt budget.
For input images, setting `jpeg_quality` (1–100) selects JPEG at the
input dimensions. Omit it to retain lossless PNG. The adapter only encodes
the supplied pixels and does not select a camera or a tracking target.
The [rotary indexer test fixture](openai_decisions/tests/testdata/decisions_indexer_replay.pbtxt) uses an in-memory replay sink.
Validate the complete preset with `joshua_validate_config` before construction.
The registry loads the [manifest](openai_decisions/model.textproto). Use `PolicyRuntime(adapter).session(...)`
with named samples and a test sink. The adapter's `session` convenience method
uses the same runtime. For ROS 2, supply [choice inputs](../inference/AGENTS.md#policy-execution)
to `InferenceHost` and open the session on its runtime. A skill binds the
sources and command sink. The host never sends a label to a scalar publisher.

The Decisions Bazel locks pin `openai==3.57.0` for the [Decisions API](https://developers.openai.com/api/docs/guides/decisions).
A live caller supplies `OPENAI_API_KEY` through its environment. An injected
SDK client with a mock HTTP transport exercises the same request and decode
path offline. The session records sample and request IDs, provider outcomes,
available token counts and admitted commands through the caller's record
callback. See [session timing and usage](../inference/AGENTS.md#asynchronous-named-action-sessions).

## Layout

```text
ai/models/
  registry.py              # manifest-driven; do not edit per model
  BUILD                    # sources + manifests filegroups
  <model>/
    <model>_config.proto   # per-model config message
    adapter.py             # InferenceAdapter subclass
    model.textproto        # entrypoint
    BUILD                  # proto targets + adapter py_library
```

| Concern | Location |
| --- | --- |
| Model enum | `ai/proto/ai_model.proto` (`ModelType`, `SingleModel` oneof) |
| Adapter contract | `ai/inference/adapter.py` |
| Manifest schema | `ai/inference/proto/model_manifest.proto` |
| Wiring | `model.textproto` + `sources` / `manifests` in this `BUILD` |

```
ai/models/<your_model>/        ai/inference/ (engine, untouched)
  <your_model>_config.proto ─▶ ai_model.proto oneof
  model.textproto + adapter.py ─▶ registry ─▶ PolicyRuntime
```

Your job per model: **config proto** + **adapter** + **manifest**. Registry
wiring is automatic from `model.textproto`.

---

## Adapter contract

For a named action policy subclass `ChoicePolicyAdapter` in
[runtime.py](../inference/runtime.py). The `settings` property supplies the
validated `policy`, `deadline_ms` and `max_receipt_age_ms`. The async context
manager `predictor(settings, client)` yields an async function of a request
and bound question. Return `Prediction` containing a `ChoiceAnswer` or
`NoCommand` plus provider details. Release clients created by the adapter on
exit. The caller retains ownership of injected clients. The runtime owns
question binding and command mapping.

For numeric policies subclass `ai.inference.adapter.InferenceAdapter`.
Tick-driven policies may also return a bounded
[action sequence](../inference/AGENTS.md#trigger-modes).

A model can predict a chunk and keep its own queue. If the adapter returns
only the current step, the model owns any remaining steps. When a tick-driven
adapter returns an `ActionSequence`, `PolicyRuntime` owns the queue and
handles scheduling, replacement, expiry and cancellation.

| Method | Required | Called | Purpose |
| --- | --- | --- | --- |
| `__init__(single_model, config)` | inherited | once, at construction | Wire up state. Call `super().__init__(...)`. Do **not** load weights here. |
| `spec() -> AdapterSpec` | **yes** (abstract) | once, after `initialize()` | Declare timing mode + minimum wiring. Validated by the host. |
| `validate() -> None` | optional | once, before `initialize()` | Check model-specific config. Raise `ValueError` on bad config. |
| `initialize() -> None` | optional | once, before serving | Heavy setup: load checkpoints, build processors. |
| `on_observation(observation) -> list[ActionCommand] \| ActionSequence \| None` | **yes** (abstract) | per decoded input message | Predict commands or buffer input. |
| `on_tick() -> list[ActionCommand] \| ActionSequence \| None` | optional | at `tick_hz`, only if `TriggerMode.TICK` | Fixed-rate control loop hook. |
| `from_config(single_model, config)` | optional classmethod | by the registry | Override only for custom construction. |
| `close() -> None` | optional | once, on shutdown | Release resources. |

### Base-class attributes

After `super().__init__(...)`:

| Attribute | Meaning |
| --- | --- |
| `self._single_model` | The `SingleModel` proto for this node. |
| `self._config` | The full `Config` proto. |
| `self._num_subscriptions` | `len(node.subscriptions)`. |
| `self._num_publishers` | `len(node.publishers)`. |

Read your config from the oneof:

```python
self._model_config = single_model.my_model_config
```

---

## Data contracts

Defined in `ai/inference/proto/inference.proto` and `ai/inference/types.py`.

### `Observation` (input)

| Field | Type | Notes |
| --- | --- | --- |
| `channel_index` | `int` | Index into `node.subscriptions`. |
| `topic` | `str` | Source ROS topic. |
| `role` | `ChannelRole` | `IMAGE`, `SCALAR`, or `UNKNOWN`. |
| `payload` | `Any` | **Already decoded.** `IMAGE` → numpy `(H, W, C)` `uint8` rgb8. `SCALAR` → `float`. |
| `timestamp_ns` | `int` | Host receive time. |

### `ActionCommand` (output)

| Field | Type | Notes |
| --- | --- | --- |
| `publisher_index` | `int` | Index into `node.publishers`. |
| `value` | `float` | The command value. |
| `normalized` | `bool` | If `True`, `value` in `[-1, 1]`; host denormalizes via actuator limits. |

### `ChannelRole`

`UNKNOWN = 0`, `IMAGE = 1`, `SCALAR = 2`. Derived from subscription
`Ros2DataType` (`IMAGE` → `IMAGE`, `FLOAT32` → `SCALAR`).

### `AdapterSpec`

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `trigger_mode` | `TriggerMode` | `EVENT` | `EVENT` or `TICK`. |
| `tick_hz` | `float` | `0.0` | Required `> 0` when `TICK`. |
| `min_subscriptions` | `uint32` | `0` | Host fails if node has fewer. |
| `min_publishers` | `uint32` | `0` | Host fails if node has fewer. |
| `named_action_policy` | `NamedActionPolicy.Requirements` | absent | Presence requires an event-driven choice session with explicit input bindings. |

Use `make_adapter_spec()` in `types.py` to default min subs/pubs to `1`.

---

## Host lifecycle

For named actions the host creates packet subscriptions before the skill
opens a session. Session entry initializes the adapter, checks the
[wiring and timing requirements](../inference/AGENTS.md#policy-execution)
and opens the predictor. Session exit closes the adapter.
Numeric policies follow the sequence below.

```
1. host selects SingleModel for this node id
2. generic node validation
3. registry.create_adapter() -> YourAdapter.from_config -> __init__
4. runtime.start() -> adapter.validate()
5. adapter.initialize()
6. spec = adapter.spec(); host validates spec
7. host creates publishers + subscriptions
8. if TICK: timer at spec.tick_hz

--- running ---
  on each message: decode -> runtime.submit -> checked commands -> publish
  if TICK: runtime.tick -> checked commands -> publish

--- shutdown ---
  runtime.close() -> adapter.close()
```

Once runtime startup begins, an initialization failure calls `adapter.close()`
before destroying the ROS node. Adapters must support cleanup after partial
initialization.

Exceptions in `on_observation` / `on_tick` are logged; one bad frame does not
crash the node.

---

## Trigger modes

### `EVENT` (reactive)

`on_observation` runs per message; you decide when to emit. Used by
`random_noise`.

```python
def spec(self):
    return AdapterSpec(trigger_mode=TriggerMode.EVENT,
                       min_subscriptions=1, min_publishers=1)
```

### `TICK` (fixed-rate)

The runtime emits one queued step or calls `on_tick()` at each host tick.
Use this mode for a fixed cadence. Often `on_observation` updates state
and returns `None`.

```python
def spec(self):
    return AdapterSpec(trigger_mode=TriggerMode.TICK, tick_hz=50.0,
                       min_subscriptions=1, min_publishers=1)
```

---

## Worked example: `Smoother` adapter

A scalar EMA smoother using `TICK` mode. Assumes i-th subscription maps to
i-th publisher.

### Step 1 — config proto

`ai/models/smoother/smoother_config.proto`:

```protobuf
syntax = "proto3";

package ai.models;

message SmootherConfig {
  double alpha = 1;    // EMA factor in (0, 1]
  double tick_hz = 2;  // output publish rate
}
```

### Step 2 — adapter

`ai/models/smoother/adapter.py`:

```python
"""Exponential moving-average smoother adapter."""

from __future__ import annotations

import threading
from typing import List, Optional

from ai.proto.ai_model_pb2 import SingleModel

from ai.inference.adapter import InferenceAdapter
from ai.inference.types import (
    ActionCommand,
    AdapterSpec,
    ChannelRole,
    Observation,
    TriggerMode,
)
from config.proto import config_pb2


class SmootherAdapter(InferenceAdapter):
    def __init__(self, single_model: SingleModel, config: config_pb2.Config):
        super().__init__(single_model, config)
        self._model_config = single_model.smoother_config
        self._alpha = self._model_config.alpha
        self._ema: List[Optional[float]] = [None] * self._num_subscriptions
        self._lock = threading.Lock()

    def spec(self) -> AdapterSpec:
        return AdapterSpec(
            trigger_mode=TriggerMode.TICK,
            tick_hz=self._model_config.tick_hz,
            min_subscriptions=1,
            min_publishers=1,
        )

    def validate(self) -> None:
        if not 0.0 < self._model_config.alpha <= 1.0:
            raise ValueError("alpha must be in (0, 1]")
        if self._model_config.tick_hz <= 0.0:
            raise ValueError("tick_hz must be > 0")
        if self._num_subscriptions != self._num_publishers:
            raise ValueError(
                "Smoother needs one publisher per subscription "
                f"({self._num_subscriptions} subs, {self._num_publishers} pubs)"
            )

    def on_observation(self, observation: Observation) -> Optional[List[ActionCommand]]:
        if observation.role != ChannelRole.SCALAR:
            return None
        with self._lock:
            index = observation.channel_index
            x = float(observation.payload)
            prev = self._ema[index]
            self._ema[index] = x if prev is None else (
                self._alpha * x + (1.0 - self._alpha) * prev
            )
        return None

    def on_tick(self) -> Optional[List[ActionCommand]]:
        with self._lock:
            if any(v is None for v in self._ema):
                return None
            values = list(self._ema)
        return [
            ActionCommand(publisher_index=i, value=float(values[i]), normalized=False)
            for i in range(self._num_publishers)
        ]
```

### Step 3 — proto catalog

Import `ai/models/smoother/smoother_config.proto` in
[`ai_model.proto`](../proto/ai_model.proto). Keep all existing identifiers
and choose unused numbers for the new model and configuration.
For this example, add `SMOOTHER = 4;` to `ModelType` and
`SmootherConfig smoother_config = 8;` to `SingleModel.model_config`.
Add `//ai/models/smoother:smoother_config_proto` to the dependencies in
[`ai/proto/BUILD`](../proto/BUILD).

### Step 4 — model `BUILD`

```python
load("@project_joshua_pip_deps//:requirements.bzl", "requirement")
load("@rules_proto//proto:defs.bzl", "proto_library")
load("@rules_python//python:defs.bzl", "py_library")
load("@rules_python//python:proto.bzl", "py_proto_library")

package(default_visibility = ["//visibility:public"])

exports_files(["model.textproto"])

proto_library(
    name = "smoother_config_proto",
    srcs = ["smoother_config.proto"],
)

py_proto_library(
    name = "smoother_config_py_proto",
    visibility = ["//visibility:public"],
    deps = [":smoother_config_proto"],
)

py_library(
    name = "adapter",
    srcs = ["adapter.py"],
    data = ["model.textproto"],
    deps = [
        "//ai/proto:ai_model_py_proto",
        "//ai/inference:adapter",
        "//ai/inference:types",
        "//config/proto:config_py_proto",
        requirement("protobuf"),
    ],
)
```

Keep heavy dependencies such as torch and lerobot on the model targets that use them.

### Step 5 — manifest and filegroups

`ai/models/smoother/model.textproto`:

```text
name: "smoother"
model_type: SMOOTHER
entrypoint: "ai.models.smoother.adapter:SmootherAdapter"
```


In `ai/models/BUILD`, add to `sources` and `manifests`:

```python
"//ai/models/smoother:adapter",
"//ai/models/smoother:model.textproto",
```

Do **not** edit `registry.py`. Register pip hubs in `MODULE.bazel` per
[`../AGENTS.md`](../AGENTS.md).

### Step 6 — config preset

```text
ai {
  models {
    single_models {
      model_type: SMOOTHER
      node {
        id: 5
        node_type: INFERENCE
        qos_setting {}
        subscriptions {
          ros2_data_type: FLOAT32
          topic: "sts3215_encoder_1_state"
        }
        publishers {
          ros2_data_type: FLOAT32
          topic: "sts_motor_1/position"
        }
      }
      smoother_config {
        alpha: 0.2
        tick_hz: 50.0
      }
    }
  }
}
```

### Step 7 — build and run

```bash
bazel build //ai/models/smoother:adapter //ros2:inference
./hooks/lint_check.sh --fix

source /opt/ros/humble/setup.bash
bazel run //ros2:inference -- inference 5 \
  $PWD/config/config_preset/<robot>/<preset>.pbtxt
```

---

## Reference details

### Publishing

- Only **`FLOAT32`** publishers are supported today.
- `normalized=True` requires the publisher topic to match an actuator
  subscription in `robot.actions` for limit lookup. Use `normalized=False`
  to publish raw values.

### Observation decoding

| `ros2_data_type` | `role` | `payload` |
| --- | --- | --- |
| `IMAGE` | `ChannelRole.IMAGE` | numpy `(H, W, C)` `uint8` rgb8 |
| `FLOAT32` | `ChannelRole.SCALAR` | `float` |
| other | `ChannelRole.UNKNOWN` | raw message (avoid) |

### Threading

`on_observation` and `on_tick` run on the rclpy executor. Guard shared state
with a `threading.Lock` when using `TICK` with multiple subscriptions.

### Validation

- Model-specific checks → `validate()`.
- Structural requirements → `spec()` (host enforces).

---

## Testing without ROS

```python
import time

from ai.models.smoother.adapter import SmootherAdapter
from ai.inference.types import ChannelRole, Observation

adapter = SmootherAdapter(single_model, config)
adapter.validate()
adapter.initialize()

adapter.on_observation(
    Observation(0, "joint_0", ChannelRole.SCALAR, 100.0, time.time_ns())
)
commands = adapter.on_tick()
assert commands[0].publisher_index == 0
```

---

## Common pitfalls

- Loading weights in `__init__` — use `initialize()`.
- Forgetting `super().__init__(single_model, config)`.
- Wrong proto `oneof` field number on `SingleModel`.
- `TICK` without `tick_hz > 0`.
- `normalized=True` on a non-actuator topic.
- Heavy deps on shared targets instead of the model `adapter` target.
- Mutable state without a lock under `TICK` + multiple subscriptions.

---

## Checklist

- [ ] `ai/models/<model>/<model>_config.proto`
- [ ] `ai/models/<model>/adapter.py` (`spec()`, `on_observation()` minimum)
- [ ] `ai/models/<model>/model.textproto`
- [ ] `ai/models/<model>/requirements.in` + lock (only when deps exceed the global base)
- [ ] `ai/proto/ai_model.proto` + `ai/proto/BUILD`
- [ ] `ai/models/BUILD` — `sources`, `manifests`
- [ ] Config preset `single_models` entry
- [ ] `MODULE.bazel` — `joshua_pip_<model>` hubs (only when the model has a lock)
- [ ] `bazel build //ros2:inference` and lint clean

The engine (`ai/inference/`) is never modified.
