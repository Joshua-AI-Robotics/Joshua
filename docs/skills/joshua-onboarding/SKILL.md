---
name: joshua-onboarding
description: Use when onboarding a new user or coding agent to Joshua, leading with hardware integration and actuators while supporting simulation, AI models, ROS 2, UI, docs, and runtime observation without requiring MCP.
---

# Joshua onboarding

Onboard to Joshua directly from the repository checkout using normal workspace
tools, Docker Compose, and Bazel CLIs. **MCP is not required for onboarding,
configuration, hardware discovery, or development.**

Lead with hardware and actuator integration when the user's goal is open-ended.
Ask for the user's goal only if it is unclear. Work agent-first by default, and
switch to one-checkpoint-at-a-time teaching when the user asks to learn along
the way.

## 1. Start with hardware and check prerequisites only if needed

Do not run host bootstrap or skill-install scripts unconditionally. Check what
is already available first and ask before modifying host setup. Never access
`/dev/*` or NICs, flash firmware, or launch real hardware unless the user
explicitly requests it in the current turn and confirms the hardware setup is
ready.

1. For configuring or adding hardware, start with
   [joshua-guided-integration](../joshua-guided-integration/SKILL.md). Use the
   [Add an actuator](../joshua-guided-integration/references/add-actuator.md)
   example when teaching or working on an actuator task, not for unrelated
   sensor or non-actuator requests.
2. Confirm Docker Engine and Docker Compose v2 are available on x86_64 Ubuntu
   22.04/24.04 (macOS is not supported). Only if initial host setup is needed,
   point to [getting started](../../GETTING_STARTED.md) and
   `sudo ./scripts/setup.sh` (with `--cpu` on hosts without an NVIDIA GPU).
3. Verification commands run in `test-u24` (Ubuntu 24.04 / Jazzy / Python 3.12)
   or `test-u22` (Ubuntu 22.04 / Humble / Python 3.10) with
   `ENABLE_MOCK_SERIAL_PORTS=false`, requiring no GPU and no persistent dev
   container.
4. Installing repo skills (`./scripts/install-skills.sh`) is optional and only
   needed when the user wants skill discovery wired into local agent folders.

## 2. Route by use case (hardware first)

Inspect relevant files first, then follow the matching entry point.

| Use case | Read first | Primary workflow or command |
| --- | --- | --- |
| **Add an actuator or new hardware (board, comm, motor, sensor, firmware)** | [Guided integration](../joshua-guided-integration/SKILL.md), [Add an actuator](../joshua-guided-integration/references/add-actuator.md), [robot contract](../../../robot/AGENTS.md), [hardware catalog](../../hardware_catalog/AGENTS.md) | Inspect support, reuse or implement driver/factory + tests + catalog entry |
| **Configure existing hardware or edit a `.pbtxt` preset** | [Guided integration](../joshua-guided-integration/SKILL.md), [config contract](../../../config/AGENTS.md) | Edit the user's preset and validate that exact path via [guided integration](../joshua-guided-integration/SKILL.md#3-authoritative-verification-commands-no-hardware-touched) |
| **Add or run AI models and policies** | [AI contract](../../../ai/AGENTS.md) | Register adapter/manifest in `ai/models/`, validate preset |
| **Run an existing simulation preset (no hardware)** | [Getting started](../../GETTING_STARTED.md#simulation), [simulation contract](../../../simulation/AGENTS.md) | Inspect the entire requested preset, confirm matching mode, backend, and no real device endpoints (stop on any mismatch or real endpoint), validate that exact path, then launch it via the documented procedure with the CPU override if needed and verify the result without edits |
| **Add or edit a simulation scene or backend** | [Simulation contract](../../../simulation/AGENTS.md) | Add or edit scene/adapter under `simulation/`, validate preset |
| **Add ROS 2 nodes, messages, or launcher logic** | [ROS 2 contract](../../../ros2/AGENTS.md), [launcher contract](../../../launcher/AGENTS.md) | Implement node/contract + unit tests |
| **Develop the Web UI** | [UI guide](../../../ui/README.md) | Follow `ui/README.md` local dev and test commands |
| **Add or update subsystem `AGENTS.md`** | [Add subsystem doc](../joshua-add-subsystem-doc/SKILL.md), [doc contract](../../AGENTS.md) | Update doc + run `./hooks/agents_doc_check.sh` |
| **Observe a running robot or sim (zero-MCP)** | [ROS 2 contract](../../../ros2/AGENTS.md), [UI guide](../../../ui/README.md) | Use `ros2 topic list/echo`, `rosbag2`, or Web UI inside the runtime stack |
| **Observe a running robot from an AI IDE (opt-in MCP)** | [MCP setup](../../MCP_SETUP.md) | `./scripts/joshua_mcp.sh setup` (strictly opt-in, read-only runtime observation) |

## 3. Core verification loop (no hardware touched)

For config validation, factory inspection, and hardware catalog checks, use the
authoritative commands in
[joshua-guided-integration](../joshua-guided-integration/SKILL.md#3-authoritative-verification-commands-no-hardware-touched)
against the user's actual `.pbtxt` path. Run matching CI suites and repo checks
before opening a PR against `develop`.

```bash
# CI-representative test suites
docker compose run --rm test-u22
docker compose run --rm test-u24

# Formatting and docs/skills checks
./hooks/lint_check.sh --fix
./hooks/agents_doc_check.sh
./hooks/skills_doc_check.sh
```

## 4. Safety and gotchas

- **Hardware safety is mandatory.** Read [AGENTS.md hardware safety](../../../AGENTS.md#hardware-safety--read-this-first) before launching any preset. Never assume a filename is safe because `so100/sim_mirror.pbtxt` uses `MODE_SIMULATION` yet opens real `/dev/ttyACM1`, and EtherCAT `interface_name` drives real hardware over a NIC. Never launch real hardware or flash firmware unless explicitly requested in the current turn and the user confirms the hardware setup is ready.
- **Bare `bazel test //...` is not CI-representative.** Always pass `--config=u22` or `--config=u24`, `--config=x86-base`, and the matching `python_version`, or run `docker compose run --rm test-u22` / `test-u24`.
- **Schema enum does not equal implemented support.** A board, transport, or sensor enum in `.proto` may be rejected by the C++ factory. Verify implemented software paths in [supported components](../../SUPPORTED_COMPONENTS.md) or via `list_supported_components`, and physical test history in [hardware catalog](../../hardware_catalog/AGENTS.md).
- **MCP is opt-in runtime observation only.** Do not block onboarding or static edits on `./scripts/joshua_mcp.sh setup`.
