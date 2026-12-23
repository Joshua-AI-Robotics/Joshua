# AI inference

Follow the repository [AGENTS.md](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `ai/`; child directories inherit it unless they add local rules.

The ROS executable starts `host_main` directly with Bazel Python.
The previous environment launcher and recording pipeline have been retired.
Use [the adapter guide](models/AGENTS.md) for registration.

## Architecture contract

Inference adapters own model-specific loading and observation handling. The
shared host/registry owns model discovery and dispatch; add adapters through the
existing manifest/spec interface instead of model switches in the shared host.
Use ROS topics and existing recording interfaces for data flow. Training/demo
recording remains separate from runtime inference and hardware ownership.

Keep model-specific dependencies on that model's adapter target and lockfiles.
Shared host/registry targets use shared dependencies only. Both Bazel imports
and runtime venv locks must cover the adapter's imports. Never move robot setup
or device ownership into a model adapter.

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

   Keep deps on the model's `adapter` target only — not on shared `host` or
   `registry`.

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
| [`inference/`](inference/) | Inference engine: ROS host, launcher, per-model venvs |
| [`models/`](models/) | Model plug-ins: adapters, config protos, manifests, locks |
| [`proto/`](proto/) | Shared catalog (`ModelType`, `SingleModel`) |

**Related docs**

- Model plug-ins (adapter contract, worked example): [`models/AGENTS.md`](models/AGENTS.md)

---

## Inference architecture

```
config preset (.pbtxt)
       │
       ▼
ros2/inference.py  ──▶  inference_launcher
       │                    reads config → ModelType
       │                    loads model.textproto manifest
       │                    ensure_model_env → os.execve
       ▼
host_main  ──▶  InferenceHost (rclpy Node)
       │           decode ROS → Observation
       │           registry.create_adapter() → InferenceAdapter
       │           publish ActionCommand → ROS
       ▼
ai/models/<model>/adapter.py   (ROS-free plug-in, in model venv)
```

**Engine vs plug-in**

- **Engine** (`ai/inference/`) owns ROS (pub/sub, QoS, decoding, scheduling).
  You do not edit it to add a model.
- **Plug-in** (`ai/models/<model>/`) owns model logic in a **dedicated venv**.
  Adapters receive `Observation` and return `ActionCommand`; they never
  import `rclpy`.

**Registry** (`ai/models/registry.py`) is manifest-driven: it loads
`ai/models/<model>/model.textproto` and imports the adapter entrypoint on
demand. You do not edit `registry.py` when adding a model.

---

## Per-model dependencies

Every model runs in its own venv. The launcher always re-execs into a cached
environment built from **two layers**:

</details>

---

## Adding a model

Follow the model registration and verification procedure in [AGENTS.md](AGENTS.md#adding-a-model).

## Bazel vs runtime deps

Declare dependencies on the adapter target. The runtime uses the Python
interpreter and dependencies packaged by Bazel.

## Directory navigation

- [inference/](inference/AGENTS.md)
- [models/](models/AGENTS.md)
