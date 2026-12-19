# AI and data pipelines

Follow the repository [AGENTS.md](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `ai/`; child directories inherit it unless they add local rules.

## Architecture contract

A policy can run on its own. An optional agent selects a capability and can
propose a goal for a configured skill. Keep these responsibilities independent
so one provider can plan a task while another predicts actions.

- The [agent](inference/agent.py) receives offered routes, capabilities and
  progress. The application decides which routes to expose and execute.
- The [goal controller](inference/goals.py) manages one skill's lifetime,
  goal admission, observations and cancellation. The skill tracks revisions
  and binds the robot's configured evidence and command sink.
- A policy adapter owns its weights or client, model-specific preprocessing,
  prediction and output conversion. The [policy runtime](inference/runtime.py)
  owns startup, validation, action scheduling and shutdown.
- The ROS host or the skill connects the runtime to existing ROS interfaces.
  Keep device ownership in the robot stack and recording in the data pipeline.

Use the existing registry, manifest and spec to select policies. The protobuf
preset remains authoritative for robot setup. A chat goal can change the task
within those capabilities. It cannot add joints, publishers or actions.

Keep provider dependencies on that provider's targets and locks. Shared code
must work without a model SDK, checkpoint or chat server.

## Adding a model

1. **Directory** — `ai/models/<model>/` with:
   - `<model>_config.proto` — per-model config message
   - `adapter.py` — `InferenceAdapter` subclass
   - `model.textproto` — entrypoint; optional `requirements_lock`
   - `BUILD` — proto targets + `adapter` `py_library`
   - `requirements.in` — only if the model needs deps beyond the global base

2. **Locks** (when needed) — `tools/lock_model.sh <model>` for model-specific
   `requirements.lock` / `requirements_3.12.lock`

3. **Catalog** — in `ai/proto/ai_model.proto`:
   - new `ModelType` enum value
   - new `oneof model_config` field on `SingleModel`
   - add proto dep in `ai/proto/BUILD`

4. **Bazel pip hub** — in `MODULE.bazel` (mirror existing models):

   ```python
   pip.parse(
       hub_name = "joshua_pip_<model>",
       python_version = "3.10",
       requirements_lock = "//ai/models/<model>:requirements.lock",
   )
   pip.parse(
       hub_name = "joshua_pip_<model>_312",
       python_version = "3.12",
       requirements_lock = "//ai/models/<model>:requirements_3.12.lock",
   )
   use_repo(pip, "joshua_pip_<model>")
   use_repo(pip, "joshua_pip_<model>_312")
   ```

5. **Adapter BUILD deps** — global base via `requirement()`; model-only via
   `model_requirement()` (only when the model has a pip hub):

   ```python
   load("@project_joshua_pip_deps//:requirements.bzl", "requirement")
   load("//ai/models:requirements.bzl", "model_requirement")

   deps = [
       "//ai/inference:adapter",
       "//ai/inference:types",
       requirement("protobuf"),
   ] + model_requirement("smolvla", "torch")  # model-specific only
   ```

   Keep model dependencies on the provider targets that use them, including
   the adapter, optional agent and their shared client.

6. **Aggregate** — in `ai/models/BUILD`:
   - add `//ai/models/<model>:adapter` to `sources`
   - add `//ai/models/<model>:model.textproto` to `manifests`
   - add `//ai/models/<model>:requirements.lock` to `locks`

7. **Preset** — `config/config_preset/.../*.pbtxt` with a `single_models`
   entry for the inference node.

8. **Verify**

   ```bash
   bazel build //ai/models/<model>:adapter //ros2:inference
   ./hooks/lint_check.sh --fix
   ```

References: [`random_noise/`](models/random_noise/) (base venv only),
[`smolvla/`](models/smolvla/) (base + model lock).


Run adapter/host tests and build the changed adapter plus `//ros2:inference` in
Docker. Loading a model or replaying data does not authorize motor commands.

## AI stack

Joshua's AI code is organized around a **model-agnostic inference engine** and
**per-model plug-ins**. Config presets select which model runs on which node;
the engine never imports model-specific libraries directly.

| Package | Role |
| --- | --- |
| [`inference/`](inference/) | Agent and goal contracts, policy runtime, ROS host and launcher |
| [`models/`](models/) | Policy adapters, optional agents, config protos, manifests and locks |
| [`proto/`](proto/) | Shared catalog (`ModelType`, `SingleModel`) |
| [`train/`](train/) | Data collection (`DataStore`) — separate from inference |

**Related docs**

- Model plug-ins (adapter contract, worked example): [`models/AGENTS.md`](models/AGENTS.md)

---

## Inference architecture

```text
Goal selection (optional)
  Agent → application → GoalController → skill
  Agent ← application ← goal feedback ← skill

Policy execution
  Protobuf preset → registry → policy adapter
                                    ↕
  ROS host or skill → samples → PolicyRuntime → checked actions → sink
```

The [registry](models/registry.py) imports the entrypoint from the selected
model's manifest. The ROS launcher prepares the model environment and starts
`InferenceHost`. SmolVLA and RandomNoise use scalar publishers. The camera
demo binds named samples and commands explicitly for live, simulation and
replay runs. Both paths use the [runtime contract](inference/AGENTS.md).

Agents are supplied by the calling application. For example, the chat router
uses [DecisionsAgent](models/decisions/agent.py) by default. An application can
supply another agent without changing policy registration. A new skill needs
a source of observations, a command binding and a way to report progress.

## Per-model dependencies

The ROS inference launcher re-execs into a cached model environment with
two layers. Standalone Bazel tools use their declared dependencies.

1. **Global base** — `requirements.lock` / `requirements_3.12.lock` at repo root.
2. **Model-specific** — optional `ai/models/<model>/requirements.lock`, installed
   **after** the base so model pins can override (e.g. SmolVLA's `Pillow==11.2.1`).

```text
name: "smolvla"
model_type: SMOLVLA
entrypoint: "ai.models.smolvla.adapter:SmolVlaAdapter"
requirements_lock: "ai/models/smolvla/requirements.lock"
python_version: "3.10"
```

Models with no extra pip deps (e.g. `random_noise`) omit `requirements_lock`;
their venv is the global base only.

`requirements.in` under each model should list **only** packages not already
in the root `requirements.txt`. Regenerate with `tools/lock_model.sh <model>`.

On Python 3.12, `requirements.lock` in the manifest maps to
`requirements_3.12.lock` in the same directory when that file exists.

Venv cache key hashes **base lock + model lock**. Cached at
`~/.cache/joshua/envs/<model>-<fingerprint>`. Clear stale envs:

```bash
rm -rf ~/.cache/joshua/envs/<model>-*
```

---

## Bazel vs runtime deps

| Layer | Purpose |
| --- | --- |
| **Bazel** | Global `requirement()` + optional `model_requirement()` for model hub |
| **Runtime** | `pip install -r requirements.lock [-r model.lock]` into model venv |

Both layers must cover what the adapter imports. Global pins stay in the root
lock; model locks hold only model-specific closures.

---

## Data collection (not inference)

Recording demos uses `ai/train/data_store.py` and is independent of the
inference plug-in system. See [`train/AGENTS.md`](train/AGENTS.md).

Training (BC, RL) is not implemented. The former RL pipeline and the training
RFC that described its planned replacement have been removed.

## Directory navigation

- [inference/](inference/AGENTS.md)
- [models/](models/AGENTS.md)
- [train/](train/AGENTS.md)
