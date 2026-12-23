# AI inference

Follow the repository [AGENTS.md](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `ai/`; child directories inherit it unless they add local rules.

The ROS executable starts `host_main` directly with Bazel Python.
The previous environment launcher and recording pipeline have been retired.
Use [the adapter guide](models/AGENTS.md) for registration.

## Architecture contract

- A policy adapter owns its weights or client, model-specific preprocessing,
  prediction and output conversion. The [policy runtime](inference/runtime.py)
  owns startup, validation, action scheduling and shutdown.
- `InferenceHost` connects one policy runtime to ROS 2. It publishes scalar
  commands and hands decoded packets to the skill for named actions. The
  skill supplies the choice session's command sink. Keep device ownership
  in the robot stack and recording in the data pipeline.

Use the existing registry, manifest and spec to select policies. The protobuf
preset remains authoritative for robot setup.

Keep provider dependencies on that provider's targets and locks. Shared code
must work without a model SDK, checkpoint or chat server.

## Adding a model

1. **Directory** — Add a config proto, adapter, BUILD targets and a manifest
   under `ai/models/<model>/`.

2. **Dependencies** — Declare imports through Bazel. Runtime manifests specify
   the entrypoint and model identity only.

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
   ] + model_requirement("my_model", "torch")  # model-specific only
   ```

   Keep model dependencies on the provider targets that use them, including
   the adapter and its client.

6. **Aggregate** — in `ai/models/BUILD`:
   - add `//ai/models/<model>:adapter` to `sources`
   - add `//ai/models/<model>:model.textproto` to `manifests`

7. **Preset** — `config/config_preset/.../*.pbtxt` with a `single_models`
   entry for the inference node.

8. **Verify**

   ```bash
   bazel build //ai/models/<model>:adapter //ros2:inference
   ./hooks/lint_check.sh --fix
   ```

See [`random_noise/`](models/random_noise/) for a model using only the base environment.


Run adapter/host tests and build the changed adapter plus `//ros2:inference` in
Docker. Loading a model or replaying data does not authorize motor commands.

## Execution

The entry point is [ros2/inference.py](../ros2/inference.py). It starts
[host_main](inference/host_main.py) in the same interpreter. The host reads
the model configuration and loads the registered adapter. It never runs pip.

<details>
<summary>Previous architecture, retained for migration from older presets</summary>

## AI stack

Joshua's AI code is organized around a **model-agnostic inference engine** and
**per-model plug-ins**. Config presets select which model runs on which node;
the engine never imports model-specific libraries directly.

| Package | Role |
| --- | --- |
| [`inference/`](inference/) | Policy runtime, ROS host and launcher |
| [`models/`](models/) | Policy adapters, config protos, manifests and locks |
| [`proto/`](proto/) | Shared catalog (`ModelType`, `SingleModel`) |

**Related docs**

- Model plug-ins (adapter contract, worked example): [`models/AGENTS.md`](models/AGENTS.md)

---

## Inference architecture

```text
ROS 2 policy execution
  InferenceHost → registry → adapter selected by the preset
  InferenceHost owns one PolicyRuntime for that adapter
    Single-step action  Observations → runtime → scalar commands → ROS publishers
    Action sequence     ROS timer → runtime → one queued batch per tick
    Named action        ROS packets → skill → runtime session → checked command → skill sink
```

The [registry](models/registry.py) imports the entrypoint from the selected
model's manifest. The ROS launcher prepares the model environment and starts
`InferenceHost` for single-step adapters such as SmolVLA and RandomNoise. A skill
can start the same host with explicit packet bindings. Applications without
a ROS node can use the [runtime contract](inference/AGENTS.md) directly.

## Per-model dependencies

The ROS inference launcher re-execs into a cached model environment with
two layers. Standalone Bazel tools use their declared dependencies.

</details>

---

## Bazel vs runtime deps

Declare dependencies on the adapter target. The runtime uses the Python
interpreter and dependencies packaged by Bazel.

## Directory navigation

- [inference/](inference/AGENTS.md)
- [models/](models/AGENTS.md)
