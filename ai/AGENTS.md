# AI inference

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
- `InferenceHost` connects one policy runtime to ROS 2. It publishes scalar
  commands and hands decoded packets to the skill for named actions. The
  skill supplies the choice session's command sink. Keep device ownership
  in the robot stack. Use ROS 2 interfaces for recording.

Use the existing registry, manifest and spec to select policies. The protobuf
preset remains authoritative for robot setup. A chat goal can change the task
within those capabilities. It cannot add joints, publishers or actions.

Keep provider dependencies on that provider's targets and locks. Shared code
must work without a model SDK, checkpoint or chat server.

## Adding a model

1. **Directory** — Add a config proto, adapter, BUILD targets and a manifest
   under `ai/models/<model>/`.

2. **Dependencies** — Declare imports on the adapter’s Bazel target. The
   manifest identifies the model and its entrypoint.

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
   the adapter, optional agent and their shared client.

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

See the [RandomNoise adapter](models/random_noise/) for a single-step example.

Run adapter/host tests and build the changed adapter plus `//ros2:inference` in
Docker. Loading a model or replaying data does not authorize motor commands.

## Execution

The entry point is [ros2/inference.py](../ros2/inference.py). It starts
[host_main](inference/host_main.py) in the same interpreter. The host reads
the model configuration and loads the registered adapter. It never runs pip.

## Inference architecture

```text
Goal selection (optional)
  Agent → application → GoalController → skill
  Agent ← application ← goal feedback ← skill

ROS 2 policy execution
  InferenceHost → registry → adapter selected by the preset
  InferenceHost owns one PolicyRuntime for that adapter
    Single-step action  Observations → runtime → scalar commands → ROS publishers
    Action sequence     ROS timer → runtime → one queued batch per tick
    Named action        ROS packets → skill → runtime session → checked command → skill sink
```

The [registry](models/registry.py) imports the entrypoint from the selected
model’s manifest. The ROS 2 entry point runs numeric adapters such as
RandomNoise. The live camera demo starts the same host with explicit packet
bindings for named actions. Simulation and replay use the same
[runtime contract](inference/AGENTS.md) directly without a ROS node.

Agents are supplied by the calling application. For example, the chat router
uses [OpenAIDecisionsAgent](models/openai_decisions/agent.py) by default. An application can
supply another agent without changing policy registration. A new skill needs
a source of observations, a command binding and a way to report progress.

## Directory navigation

- [inference/](inference/AGENTS.md)
- [models/](models/AGENTS.md)
