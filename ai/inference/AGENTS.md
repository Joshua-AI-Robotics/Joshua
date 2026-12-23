# Inference engine

Follow the repository [instructions](../../AGENTS.md) and applicable ancestor
`AGENTS.md` files before changing or running this subsystem.

Model-agnostic ROS2 inference host and launcher. Concrete models live in
[`ai/models/<model>/`](../models); this package does not import them directly.

**Adding a model:** [`../AGENTS.md`](../AGENTS.md) (workflow and checklists).
**Adapter API and worked example:** [`../models/AGENTS.md`](../models/AGENTS.md).

## Architecture

```
ai/models/<model>/        ai/inference/  (this package)
  model.textproto ─────▶  manifest.load_manifest()
  adapter.py      ─────▶  registry ─▶ InferenceHost

ROS2 topics ─▶ InferenceHost (rclpy Node)
                 │  pub/sub, QoS, decode → Observation
                 ▼
              InferenceAdapter (ROS-free, in ai/models/<model>/)
                 ▼
              ActionCommand(s) ─▶ host publishes to ROS
```

## Key files

The ROS binary imports `host_main.py` directly. It now sets up ROS imports in
the original interpreter, replacing the former post-re-exec stage.

| File | Role |
| --- | --- |
| `host_main.py` | Post-re-exec entry: ROS paths + `InferenceHost` |
| `host.py` | `InferenceHost` node |
| `manifest.py` | Load `model.textproto`, resolve workspace paths |
| `adapter.py` | `InferenceAdapter` base class |
| `types.py` | `Observation`, `ActionCommand`; re-exports proto enums |
| `observation_codec.py` | ROS message → canonical payloads |
| `proto/inference.proto` | `ChannelRole`, `TriggerMode`, `AdapterSpec` |
| `proto/model_manifest.proto` | `ModelManifest` (model identity and entrypoint) |

## Trigger modes

- `EVENT` — `on_observation` per decoded message; adapter buffers internally.
- `TICK` — host also calls `on_tick` at `AdapterSpec.tick_hz`.
