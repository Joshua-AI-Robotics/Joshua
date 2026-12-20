---
name: joshua-onboarding
description: Use when onboarding a new user or coding agent to Joshua for any use case (environment setup, simulation, hardware configuration, adding new hardware/drivers/firmware, AI models, ROS 2, UI, docs, or observing a running robot) without requiring MCP.
---

# Joshua onboarding

Read [AGENTS.md](../../../AGENTS.md) and the relevant directory instructions.
Work directly from the checkout. Skill installation and MCP are optional.

- Ask what the user wants to accomplish only if the goal is unknown.
- By default, do the requested work, verify it, and report the exact files,
  checks, results, and limitations. Keep the user's chosen preset.
- For “walk me through it”, give one checkpoint at a time. Ask for a
  prediction or observation and wait for the reply before continuing.
  For a first example, follow [SO-100 from preset to playback](references/first-simulation.md).
- Check only prerequisites needed for the task. Use [Getting started](../../GETTING_STARTED.md)
  for Docker, Humble/Jazzy, and CPU/GPU options. Leave host setup and skill
  installation alone unless requested.

## Choose the workflow

Before any launch, follow [hardware safety](../../../AGENTS.md#hardware-safety--read-this-first).
Read the entire preset, including serial, network, and camera endpoints.
Even simulation can use real devices. Hardware runs and firmware flashing
require an explicit current-turn request and confirmation of hardware setup.

For interactive simulation, set `preset` to the requested repository-relative
path. Use the SO-100 example `preset=config/config_preset/so100/sim_interactive.pbtxt`
only if the user hasn't chosen a preset. Inspect and [validate](#verify-the-work)
that same file before launch. Confirm that `general.operation_mode` is
`MODE_SIMULATION`, `simulation.mode` is `MODE_INTERACTIVE`, and the selected
backend (MuJoCo by default) supports interactive mode. A valid `MODE_PASSIVE`
preset plays a recording. If any check fails, stop and resolve the mismatch
with the user. Never silently switch presets or override the mode.

| Use case | Read first | Primary workflow / command |
| --- | --- | --- |
| **Launch the interactive simulator** | [Getting started](../../GETTING_STARTED.md), [simulation contract](../../../simulation/AGENTS.md) | With a working display and all safety checks passed, use `CONFIG="/workspace/${preset:?set the preset path}" docker compose run --rm run-u24` (apply the CPU override if needed). |
| **Configure existing hardware / edit `.pbtxt`** | [Guided integration](../joshua-guided-integration/SKILL.md), [config contract](../../../config/AGENTS.md) | Edit preset, then run `//config:joshua_validate_config` in Docker |
| **Add new hardware (board, comm, motor, sensor, firmware) + catalog** | [Guided integration](../joshua-guided-integration/SKILL.md), [robot contract](../../../robot/AGENTS.md), [firmware](../../../firmware/AGENTS.md), [hardware catalog](../../hardware_catalog/AGENTS.md) | Check reuse, implement driver/factory + tests + catalog entry |
| **Add or run AI models / policies** | [AI contract](../../../ai/AGENTS.md) | Register adapter/manifest in `ai/models/`, validate preset |
| **Add simulation scene or backend** | [Simulation contract](../../../simulation/AGENTS.md) | Add scene/adapter under `simulation/`, validate preset |
| **Add ROS 2 nodes, messages, or launcher logic** | [ROS 2 contract](../../../ros2/AGENTS.md), [launcher contract](../../../launcher/AGENTS.md) | Implement node/contract + unit tests |
| **Develop the Web UI** | [UI guide](../../../ui/README.md) | Follow `ui/README.md` local dev and test commands |
| **Add or update subsystem `AGENTS.md`** | [Add subsystem doc](../joshua-add-subsystem-doc/SKILL.md), [doc contract](../../AGENTS.md) | Update doc + run `./hooks/agents_doc_check.sh` |
| **Observe a running robot or sim (zero-MCP)** | [ROS 2 contract](../../../ros2/AGENTS.md), [UI guide](../../../ui/README.md) | Use `ros2 topic list/echo`, `rosbag2`, or Web UI inside the runtime stack |
| **Observe a running robot from an AI IDE (opt-in MCP)** | [MCP setup](../../MCP_SETUP.md) | `./scripts/joshua_mcp.sh setup` (strictly opt-in, read-only runtime observation) |

## Verify the work

For each requested or edited preset in the checkout, set `preset` to its
actual repository-relative path. From the repository root on x86_64, run
the Jazzy validator without launching Joshua.

```bash
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_validate_config -- --config "/workspace/${preset:?set the preset path}"
```

Match JSON `config_path` to `/workspace/$preset` before reporting success.
Require exit 0, `scope=config_integrity`, `result=valid`, and `status_code=OK`.
For a different mount, check its exact container path. Never substitute a sample.

Integrity alone establishes neither implementation support nor hardware
readiness. For compiled factories and catalog checks, use the
[guided integration commands](../joshua-guided-integration/SKILL.md#3-authoritative-verification-commands-docker-dev-shell).
Follow the applicable [test](../../../AGENTS.md#test), [lint](../../../AGENTS.md#lint),
and [documentation checks](../../AGENTS.md#verification).
