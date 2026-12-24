---
name: joshua-guided-integration
description: Use when configuring existing Joshua hardware, editing robot `.pbtxt` presets, implementing a new board/comm/motor/sensor/firmware component, or updating `docs/hardware_catalog/` records using direct workspace edits and Docker/Bazel CLIs (no MCP required).
---

# Guided hardware integration

Configure existing Joshua hardware, implement a new hardware component, or
record hardware validation evidence directly from the repository using workspace
edits and the authoritative Docker/Bazel CLIs. **MCP is not required.**

## 1. Discover current support from the repository

Ask which hardware the user has and what they want it to do, then inspect the
workspace before asking for additional facts:

1. Check implemented software paths in
   [supported components](../../SUPPORTED_COMPONENTS.md) and nearby presets
   under `config/config_preset/`.
2. Check existing hardware models and historical test records in
   `docs/hardware_catalog/*.json` (or run
   `//tools:hardware_catalog_cli -- --query devices` / `--query history`).
3. Keep the [protobuf configuration](../../../config/AGENTS.md) authoritative.
   A missing catalog entry alone does not establish incompatibility, and a
   protobuf enum alone does not establish factory support.

## 2. Follow the matching workflow

- **Configure existing hardware (`.pbtxt` preset edit):**
  1. Start from the closest compatible preset and existing driver.
  2. Gather missing device identifiers, wiring, limits
     (`operational_lower_limit` / `operational_upper_limit`), and topics from
     the user and subsystem `AGENTS.md` files.
  3. Edit the `.pbtxt` with normal IDE workspace tools.
  4. **Required validation:** Run `//config:joshua_validate_config` against the
     edited `.pbtxt` and verify declared device IDs, references, topics, and
     limits directly in the edited `.pbtxt`.
  5. Review errors and diffs with the user, then hand off physical connection
     and runtime bring-up using the subsystem's documented procedure.

- **Implement a new component (board, comm, motor/actuator, sensor, firmware):**
  1. Check whether an existing board, transport, motor, or sensor
     implementation can be reused; verify compiled factories with
     `//config:joshua_inspect_config --operation list_supported_components`.
  2. Read [robot/AGENTS.md](../../../robot/AGENTS.md) (and
     [firmware/AGENTS.md](../../../firmware/AGENTS.md) if firmware is involved)
     plus nearby factory and driver tests.
  3. Implement the driver, factory registration, unit tests, preset, and docs
     with normal IDE tools; change `.proto` only when existing fields cannot
     describe the component (add matching checks in `config/validation.cc` and
     `config/validation_test.cc`).
  4. Add or update the device record under `docs/hardware_catalog/<device>.json`
     following [hardware catalog guidance](../../hardware_catalog/AGENTS.md).
  5. **Required verification:** Run affected `bazel test` targets,
     `//config:joshua_validate_config` on touched presets,
     `//config:joshua_inspect_config --operation list_supported_components`,
     `//tools:hardware_catalog_cli -- --check`, and CI test stacks (`test-u22`,
     `test-u24`).

- **Hardware catalog / validation-history update only (no preset changes):**
  1. Scaffold or edit `docs/hardware_catalog/<device>.json` per
     [hardware catalog guidance](../../hardware_catalog/AGENTS.md).
  2. **Required verification:** Run `//tools:hardware_catalog_cli -- --check`
     and `//tools:hardware_catalog_test` (no `.pbtxt` preset is required for
     catalog-only records).

## 3. Authoritative verification commands (Docker dev shell)

Run from the host repository root against a running `joshua-u24` container (or
run the inner `bazel ...` command directly inside the container shell;
substitute `u22` / `3.10` for Humble):

```bash
# Mandatory after any .pbtxt or config/validation change:
docker compose exec joshua-u24 bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_validate_config -- --config /workspace/config/config_preset/<path>.pbtxt

# Authoritative compiled-factory / device inspection:
docker compose exec joshua-u24 bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_inspect_config -- --operation list_supported_components

# Mandatory after any docs/hardware_catalog/ change:
docker compose exec joshua-u24 bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //tools:hardware_catalog_cli -- --check
docker compose exec joshua-u24 bazel test --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //tools:hardware_catalog_test
```

## 4. Hardware safety & handoff

Follow [AGENTS.md hardware safety](../../../AGENTS.md#hardware-safety--read-this-first)
before any physical launch; firmware flashing remains a separate human-initiated
operation. Finish by reporting edited files, software checks actually run,
candidate support status, and remaining operator steps. A valid preset or
passing unit test does not establish physical hardware readiness. If live
read-only runtime observation from an AI IDE is wanted later, see
[MCP setup](../../MCP_SETUP.md).
