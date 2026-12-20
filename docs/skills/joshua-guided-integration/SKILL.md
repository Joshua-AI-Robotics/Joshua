---
name: joshua-guided-integration
description: Use when configuring existing Joshua hardware, editing robot `.pbtxt` presets, implementing a new board/comm/motor/sensor/firmware component, or updating `docs/hardware_catalog/` records using direct workspace edits and Docker/Bazel CLIs (no MCP required).
---

# Guided hardware integration

Configure existing Joshua hardware, implement a new hardware component, or
record hardware validation evidence directly from the repository using workspace
edits and Docker/Bazel CLIs. **MCP is not required.** For a concrete actuator
walkthrough and new-driver worked reference, follow
[Add an actuator](references/add-actuator.md).

Work agent-first by default. If the user asks to learn along the way, switch to
teaching mode and walk through one checkpoint at a time. Ask before modifying
host setup. Never access `/dev/*` or NICs, flash firmware, or launch the robot
runtime unless the user explicitly requests it in the current turn and confirms
the hardware setup is ready.

## 1. Discover current support from the repository

Inspect the workspace before asking questions, then ask only for missing
hardware facts (board, transport, wiring or pins, channel or ID, units, limits,
and topic names).

1. Check implemented software paths in
   [supported components](../../SUPPORTED_COMPONENTS.md) and nearby presets
   under `config/config_preset/`.
2. Check existing hardware models and historical test records in
   `docs/hardware_catalog/*.json` (or run
   `//tools:hardware_catalog_cli -- --query devices` / `--query history`).
3. Decide whether an existing driver can be reused or a new driver is required
   before editing code, and cite the inspected source files. Keep the
   [protobuf configuration](../../../config/AGENTS.md) authoritative. A missing
   catalog entry alone does not establish incompatibility, and a protobuf enum
   alone does not establish factory support.

## 2. Follow the matching workflow

- **Configure existing hardware (`.pbtxt` preset edit).**
  1. Start from the closest compatible preset and existing driver (use
     [Add an actuator](references/add-actuator.md) Part 1 when teaching or
     adding an actuator).
  2. Gather only the missing device identifiers, wiring, limits
     (`operational_lower_limit` / `operational_upper_limit`), and topics from
     the user and subsystem `AGENTS.md` files.
  3. Edit the user's `.pbtxt` with normal workspace tools.
  4. **Required validation.** Set `preset` to the user's actual repo-relative
     `.pbtxt` path, run `//config:joshua_validate_config`, and verify the
     returned `config_path`, `scope` (`config_integrity`), `result` (`valid`),
     `status_code` (`OK`), and exit code `0`, along with declared device IDs,
     board/channel references, limits, and topics in the edited `.pbtxt`.
  5. Review errors and diffs with the user, then hand off physical connection
     and runtime bring-up under the subsystem's documented procedure.

- **Implement a new component (board, comm, motor/actuator, sensor, firmware).**
  1. Verify compiled factories with
     `//config:joshua_inspect_config -- --operation list_supported_components`
     before adding a new driver.
  2. Read [robot/AGENTS.md](../../../robot/AGENTS.md) (and
     [firmware/AGENTS.md](../../../firmware/AGENTS.md) if firmware is involved),
     nearby factory and driver tests, and
     [Add an actuator](references/add-actuator.md) Part 2.
  3. Implement the driver, factory registration, unit tests, preset, and docs
     with normal workspace tools. Change `.proto` only when existing fields
     cannot describe the component, and add matching checks in
     `config/validation.cc` and `config/validation_test.cc`.
  4. Add or update the device record under `docs/hardware_catalog/<device>.json`
     following [hardware catalog guidance](../../hardware_catalog/AGENTS.md).
  5. **Required verification.** Run focused `bazel test` targets,
     `//config:joshua_validate_config` on every touched `.pbtxt` path,
     `//config:joshua_inspect_config -- --operation list_supported_components`,
     `//tools:hardware_catalog_cli -- --check`, and CI test stacks (`test-u22`,
     `test-u24`).

- **Hardware catalog or validation-history update only (no preset changes).**
  1. Scaffold or edit `docs/hardware_catalog/<device>.json` per
     [hardware catalog guidance](../../hardware_catalog/AGENTS.md).
  2. **Required verification.** Run `//tools:hardware_catalog_cli -- --check`
     and `//tools:hardware_catalog_test` (no `.pbtxt` preset is required for
     catalog-only records).

## 3. Authoritative verification commands (no hardware touched)

Run from the host repository root using `test-u24` with
`ENABLE_MOCK_SERIAL_PORTS=false` (substitute `test-u22` / `u22` / `3.10` for
Humble). Before running validation, set `preset` to the user's actual
repo-relative `.pbtxt` path.

```bash
# Mandatory after any .pbtxt or config/validation change
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_validate_config -- --config "/workspace/${preset:?set the preset path}"

# Authoritative compiled-factory inspection
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_inspect_config -- --operation list_supported_components

# Mandatory after any docs/hardware_catalog/ change
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //tools:hardware_catalog_cli -- --check
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel test --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //tools:hardware_catalog_test
```

Confirm validation output reports the exact `/workspace/${preset}` in
`config_path`, `scope` `"config_integrity"`, `result` `"valid"`, `status_code`
`"OK"`, and exit code `0`.

## 4. Hardware safety and handoff

Follow [AGENTS.md hardware safety](../../../AGENTS.md#hardware-safety--read-this-first)
before any physical launch. Firmware flashing remains a separate human-initiated
operation. Finish by reporting edited files, software checks actually run,
candidate support status, and remaining operator steps. A valid preset or
passing unit test does not establish physical hardware readiness. If live
read-only runtime observation from an AI IDE is wanted later, see
[MCP setup](../../MCP_SETUP.md).
