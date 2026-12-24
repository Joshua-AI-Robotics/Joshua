---
name: joshua-onboarding
description: Use when onboarding a new user or coding agent to Joshua for any use case (environment setup, simulation, hardware configuration, adding new hardware/drivers/firmware, AI models, ROS 2, UI, docs, or observing a running robot) without requiring MCP.
---

# Joshua onboarding

Onboard to any Joshua workflow directly from the repository checkout using
normal IDE tools, Docker Compose, and Bazel CLIs. **MCP is not required for
onboarding, configuration, hardware discovery, or development.**

## 1. Orient the environment

1. Confirm host prerequisites (Ubuntu 22.04/24.04 x86-64, Docker Engine,
   Docker Compose v2; macOS is not supported). Run host bootstrap once if
   Docker or GPU/PTP access is not configured:

   ```bash
   sudo ./scripts/setup.sh        # add --cpu on hosts without an NVIDIA GPU
   ```

2. Pick a first-class ROS 2 stack (`joshua-u22` = Ubuntu 22.04 / Humble /
   Python 3.10; `joshua-u24` = Ubuntu 24.04 / Jazzy / Python 3.12) and build/start
   a persistent container for fast iteration (see
   [getting started](../../GETTING_STARTED.md)):

   ```bash
   # On CPU-only hosts, export COMPOSE_FILE first so every subsequent Compose
   # command (joshua-u24, run-u24, test-u22, test-u24) uses the CPU override:
   # export COMPOSE_FILE=docker-compose.yml:docker-compose.cpu.yml
   docker compose --profile u24 up -d joshua-u24
   ```

3. Install repo skills for your coding agent once per environment (optional
   outside IDEs that index local skills):

   ```bash
   ./scripts/install-skills.sh            # auto-detects installed agents
   ./scripts/install-skills.sh --target all
   ```

## 2. Route by use case (one hop to the contract)

Ask what the user wants to accomplish, inspect relevant files first, then follow
the matching entry point:

| Use case | Read first | Primary workflow / command |
| --- | --- | --- |
| **First simulation run (no hardware)** | [Getting started](../../GETTING_STARTED.md), [simulation contract](../../../simulation/AGENTS.md) | `CONFIG=config/config_preset/so100/sim_interactive.pbtxt docker compose run --rm run-u24` *(with `COMPOSE_FILE=docker-compose.yml:docker-compose.cpu.yml` on CPU-only hosts)* |
| **Configure existing hardware / edit `.pbtxt`** | [Guided integration](../joshua-guided-integration/SKILL.md), [config contract](../../../config/AGENTS.md) | Edit preset, then run `//config:joshua_validate_config` in Docker |
| **Add new hardware (board, comm, motor, sensor, firmware) + catalog** | [Guided integration](../joshua-guided-integration/SKILL.md), [robot contract](../../../robot/AGENTS.md), [firmware](../../../firmware/AGENTS.md), [hardware catalog](../../hardware_catalog/AGENTS.md) | Check reuse, implement driver/factory + tests + catalog entry |
| **Add or run AI models / policies** | [AI contract](../../../ai/AGENTS.md) | Register adapter/manifest in `ai/models/`, validate preset |
| **Add simulation scene or backend** | [Simulation contract](../../../simulation/AGENTS.md) | Add scene/adapter under `simulation/`, validate preset |
| **Add ROS 2 nodes, messages, or launcher logic** | [ROS 2 contract](../../../ros2/AGENTS.md), [launcher contract](../../../launcher/AGENTS.md) | Implement node/contract + unit tests |
| **Develop the Web UI** | [UI guide](../../../ui/README.md) | Follow `ui/README.md` local dev and test commands |
| **Add or update subsystem `AGENTS.md`** | [Add subsystem doc](../joshua-add-subsystem-doc/SKILL.md), [doc contract](../../AGENTS.md) | Update doc + run `./hooks/agents_doc_check.sh` |
| **Observe a running robot or sim (zero-MCP)** | [ROS 2 contract](../../../ros2/AGENTS.md), [UI guide](../../../ui/README.md) | Use `ros2 topic list/echo`, `rosbag2`, or Web UI inside the runtime stack |
| **Observe a running robot from an AI IDE (opt-in MCP)** | [MCP setup](../../MCP_SETUP.md) | `./scripts/joshua_mcp.sh setup` (strictly opt-in, read-only runtime observation) |

## 3. Core verification loop (no hardware touched)

Run checks matching what changed before opening a PR against `develop`:

```bash
# CI-representative test suites
docker compose run --rm test-u22
docker compose run --rm test-u24

# Static config validation / factory inspection / hardware catalog check
docker compose exec joshua-u24 bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_validate_config -- --config /workspace/config/config_preset/so100/sim_passive.pbtxt
docker compose exec joshua-u24 bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //tools:hardware_catalog_cli -- --check

# Formatting and docs/skills checks
./hooks/lint_check.sh --fix
./hooks/agents_doc_check.sh
./hooks/skills_doc_check.sh
```

## 4. Safety & gotchas

- **Hardware safety is mandatory:** Read [AGENTS.md hardware safety](../../../AGENTS.md#hardware-safety--read-this-first) before launching any preset. Never assume a filename is safe: `so100/sim_mirror.pbtxt` uses `MODE_SIMULATION` yet opens real `/dev/ttyACM1`, and EtherCAT `interface_name` drives real hardware over a NIC. Never launch real hardware or flash firmware without explicit current-turn human confirmation.
- **Bare `bazel test //...` is not CI-representative:** Always pass `--config=u22`/`u24`, `--config=x86-base`, and the matching `python_version`, or run `docker compose run --rm test-u22` / `test-u24`.
- **Schema enum ≠ implemented support:** A board, transport, or sensor enum in `.proto` may be rejected by the C++ factory. Verify implemented software paths in [supported components](../../SUPPORTED_COMPONENTS.md) or via `//config:joshua_inspect_config --operation list_supported_components`, and physical test history in [hardware catalog](../../hardware_catalog/AGENTS.md).
- **MCP is opt-in runtime observation only:** Do not block onboarding or static edits on `./scripts/joshua_mcp.sh setup`.
