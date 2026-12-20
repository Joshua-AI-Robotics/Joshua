# Add an actuator

Part 1 adds one NEMA17 stepper actuator (`lift`) on an existing ESP32 `STEP_DIR` channel in a disposable preset copy. Part 2 walks through adding a new unsupported actuator driver using the checked-in NEMA17 code as a reference.

Requirements — x86_64 Ubuntu with Docker Compose ([GETTING_STARTED.md](../../../GETTING_STARTED.md)). Build `joshua-u24` first (`docker compose build joshua-u24`) if the image is missing. Cold Bazel builds can require network access.

Read [hardware safety](../../../../AGENTS.md#hardware-safety--read-this-first) before touching real robots. Never run `//launcher:joshua_main` here because [esp32_stepper_demo.pbtxt](../../../../config/config_preset/example/esp32_stepper_demo.pbtxt) sets `MODE_TEST`, `/dev/ttyUSB0`, and omits `require_explicit_enable` (`false`). On startup, `ActionFactory` calls `StepperDriver::Init()`, which calls `channel_->Enable()` immediately so holding torque can energize before any ROS command. Subsequent `BOOL` torque messages request enable or disable and do not guard startup. The checks below do not intentionally communicate with hardware, but Compose test containers run privileged with host device access and do not provide hardware isolation. Template pins, microstepping, and limits are examples and do not establish physical readiness.

## How the actuator path works

- **Board to channel.** `robot.boards` declares `esp32_stepper_bus` and numbered `channels` ([board.proto](../../../../robot/board/proto/board.proto), [board contract](../../../../robot/board/AGENTS.md)). [board_resolver.cc](../../../../robot/board/factory/board_resolver.cc) matches `board_name` and `channel`, [motor_channel_validation.cc](../../../../robot/board/factory/motor_channel_validation.cc) checks `MOTOR_STEPPER_NEMA17` against `STEP_DIR`, and [board_factory.cc](../../../../robot/board/factory/board_factory.cc) caches the shared board.
- **Subscriber to factory to driver.** `ACTUATOR_SUBSCRIBER` ([actuator_subscriber.cc](../../../../ros2/actuator_subscriber.cc)) builds `ActuatorCommands` ([actuator_commands.cc](../../../../ros2/utils/actuator_commands.cc)), which calls `ActionFactory::CreateAction` ([action_factory.h](../../../../robot/action/factory/action_factory.h)) to open the channel and construct `StepperDriver` ([stepper_driver.h](../../../../robot/action/motors/drivers/stepper_driver.h), [stepper_driver.cc](../../../../robot/action/motors/drivers/stepper_driver.cc)).
- **Units and limits.** [action.proto](../../../../robot/action/proto/action.proto) holds `physical_*_limit`, `operational_*_limit`, and `stepper_config`. Scalar `FLOAT32` position topics carry native degrees. `StepperDriver::SetPosition` rejects values outside `[operational_lower_limit, operational_upper_limit]` without clamping and computes `angle_deg * steps_per_degree * gear_ratio`. With the template's `steps_per_degree` of `8.888889` and `gear_ratio` of `1.0`, a 90-degree target computes to `800` native steps (1/4 turn at 3200 steps/rev, calculated here with no command sent). Because the template omits `require_explicit_enable` (`false`), `ActionFactory` calls `StepperDriver::Init()`, which calls `channel_->Enable()` immediately so holding torque can energize before any ROS command. Subsequent `BOOL` torque messages request `Enable()` or `Disable()` and do not guard startup (do not launch).

## Part 1 — Add `lift` on an existing ESP32 channel

Run all blocks in one Bash shell from the repository root. Every Bazel command runs in `test-u24` with `ENABLE_MOCK_SERIAL_PORTS=false` and does not intentionally communicate with hardware. If any block exits nonzero or returns unexpected JSON, stop before continuing, inspect and keep the failed scratch copy, fix the issue, and retry that same step.

### 1. Inspect factories and validate a board-only copy

Define `validate_copy()` once, create a unique scratch directory under the repo root, inspect compiled factories, and validate a board-only copy (trimmed to start at `general {` with the template comment header and `actions` block removed).

```bash
validate_copy() {
  docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
    bazel run --config=u24 --config=x86-base \
    --@rules_python//python/config_settings:python_version=3.12 \
    //config:joshua_validate_config -- --config "/workspace/${SCRATCH_CFG:?}"
}

TEMPLATE="config/config_preset/example/esp32_stepper_demo.pbtxt" &&
SCRATCH_DIR=$(mktemp -d ./actuator.XXXXXXXX) &&
test -d "${SCRATCH_DIR:?}" &&
SCRATCH_CFG="${SCRATCH_DIR#./}/esp32_lift_demo.pbtxt" &&
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel run --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //config:joshua_inspect_config -- --operation list_supported_components &&
sed '/^general {$/,/^  actions {$/!d; /^  actions {$/d' "${TEMPLATE}" > "${SCRATCH_CFG:?}" &&
printf '}\n' >> "${SCRATCH_CFG:?}" &&
validate_copy
```

Check that `list_supported_components` reports `support_scope` `"installed"` for both `ESP32` and `MOTOR_STEPPER_NEMA17` (a listed name alone can be `unimplemented` or `test_only`, and this inventory lists compiled support only, not compatibility or physical readiness). Also verify that `validate_copy` returns `config_path` matching `/workspace/${SCRATCH_CFG}`, `scope` `"config_integrity"`, `result` `"valid"`, `status_code` `"OK"`, and exit code `0`.

### 2. Add `lift` with undeclared channel `9` (negative case)

Reuse the template's `actions` block to fill the free channel in the board-only copy (do not attach two actuators to one channel). The edit writes these `lift` fields before intentionally pointing `channel` to undeclared channel `9` for the negative check.

| Field | Value |
| --- | --- |
| `node.id` / `actuator.id` | `1` |
| `actuator_name` | `"lift"` |
| `motor_type` | `MOTOR_STEPPER_NEMA17` |
| `board_name` | `"esp32_stepper_bus"` |
| `channel` | `9` (negative test, then fixed to `0`) |
| `subscriptions.topic` | `"lift/position"` (`FLOAT32`), `"lift/torque"` (`BOOL`) |

Inspect the written fields with `grep`, then capture the expected failure exit code.

```bash
test -d "${SCRATCH_DIR:?}" &&
sed '/^general {$/,/^  actions {$/!d; /^  actions {$/d' "${TEMPLATE}" > "${SCRATCH_CFG:?}" &&
sed -n '/^  actions {$/,$ { s/esp32_stepper_1/lift/g; s/channel: 0/channel: 9/; p; }' "${TEMPLATE}" >> "${SCRATCH_CFG:?}" &&
grep -nE 'actuator_name|topic:|channel:' "${SCRATCH_CFG:?}" &&
{
  rc=0
  validate_copy || rc=$?
  echo "negative_case_exit_code=${rc}"
  test "${rc}" -eq 1
}
```

Check that `grep` shows `lift`, `lift/position`, `lift/torque`, and `channel: 9`, and that `validate_copy` returns `config_path` `/workspace/${SCRATCH_CFG}`, `scope` `"config_integrity"`, `result` `"invalid"`, `status_code` `"NOT_FOUND"`, `message` reporting `Actuator 'lift' uses channel 9 but board 'esp32_stepper_bus' does not declare it.`, and `negative_case_exit_code=1`. If the JSON fields or exit code differ, stop, inspect `${SCRATCH_CFG}`, and retry step 2.

### 3. Fix the channel, re-validate, and run focused tests

Before running the next block, predict which single field in `${SCRATCH_CFG}` must change to match the `STEP_DIR` channel declared on `esp32_stepper_bus`. Start from a clean `${TEMPLATE}` with no staged or unstaged changes, then apply the fix, re-validate, run focused unit tests, and confirm the template is unchanged against `HEAD`.

```bash
sed -i 's/channel: 9/channel: 0/' "${SCRATCH_CFG:?}" &&
validate_copy &&
docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false test-u24 \
  bazel test --config=u24 --config=x86-base \
  --@rules_python//python/config_settings:python_version=3.12 \
  //robot/action/motors/drivers:stepper_driver_test \
  //robot/action/factory:action_factory_cc_test \
  //robot/board/factory:motor_channel_validation_test &&
git diff --exit-code HEAD -- "${TEMPLATE}"
```

Verify that `validate_copy` returns `/workspace/${SCRATCH_CFG}`, `scope` `"config_integrity"`, `result` `"valid"`, `status_code` `"OK"`, and exit code `0`, all three test targets pass, and `git diff --exit-code HEAD -- "${TEMPLATE}"` prints nothing and exits `0`. If any JSON field, test result, or template diff is unexpected, stop and retain `${SCRATCH_CFG}` for inspection.

### 4. Clean up after confirming step 3

Run this block only after manually confirming that every check in step 3 succeeded.

```bash
rm -- "${SCRATCH_CFG:?}" &&
rmdir -- "${SCRATCH_DIR:?}" &&
git status --short
```

Verify that `git status --short` shows no scratch leftovers.

## Part 2 — Add a new unsupported actuator driver

When `list_supported_components` and [SUPPORTED_COMPONENTS.md](../../../SUPPORTED_COMPONENTS.md) show no matching `MotorType`, add a sibling driver using the NEMA17 files as a reference.

1. **Map protocol, transport, and channel.** Check [board.proto](../../../../robot/board/proto/board.proto) and [board_factory.cc](../../../../robot/board/factory/board_factory.cc) to confirm an existing board and `DriveInterface` carry the needed wire commands. If the board or transport itself is unsupported, implement the transport or board layer first under [robot/comm/AGENTS.md](../../../../robot/comm/AGENTS.md) and [robot/board/AGENTS.md](../../../../robot/board/AGENTS.md) before writing the motor driver.
2. **Add motor enum, schema, and validation rules first (only if needed).** Reuse existing fields in [action.proto](../../../../robot/action/proto/action.proto) when their meaning fits. Add a new `MotorType` enum value or `action_config` `oneof` message only when a distinct hardware concept is needed, keeping field numbers stable ([config/AGENTS.md](../../../../config/AGENTS.md)). Map the new `MotorType` to its allowed `DriveInterface` in [motor_channel_validation.cc](../../../../robot/board/factory/motor_channel_validation.cc) with tests in [motor_channel_validation_test.cc](../../../../robot/board/factory/motor_channel_validation_test.cc), and add static config rules in [validation.cc](../../../../config/validation.cc) and [validation_test.cc](../../../../config/validation_test.cc).
3. **Implement the driver and unit tests.** Implement [ActuatorInterface](../../../../robot/action/interfaces/actuator_interface.h) in `robot/action/motors/drivers/` and register targets in [robot/action/motors/drivers/BUILD](../../../../robot/action/motors/drivers/BUILD), mirroring [stepper_driver.h](../../../../robot/action/motors/drivers/stepper_driver.h) and [stepper_driver.cc](../../../../robot/action/motors/drivers/stepper_driver.cc). Depend only on [BoardChannel](../../../../robot/board/interfaces/board_channel.h), never on concrete board or transport headers ([robot/action/AGENTS.md](../../../../robot/action/AGENTS.md)). Validate full payloads, units, and limits before channel writes, and test with an in-memory `BoardChannel` double like `RecordingChannel` in [stepper_driver_test.cc](../../../../robot/action/motors/drivers/stepper_driver_test.cc).
4. **Register in ActionFactory.** Add the driver entry to `ActionFactory::Implementations()` in [action_factory.h](../../../../robot/action/factory/action_factory.h) and its dependency in [robot/action/factory/BUILD](../../../../robot/action/factory/BUILD). Add `MOCK`-board resolution and rejection cases in [action_factory_test.cc](../../../../robot/action/factory/action_factory_test.cc).
5. **Run verification checks.** Run your driver test, `//robot/action/factory:action_factory_cc_test`, and `//robot/board/factory:motor_channel_validation_test` in `test-u24` with `ENABLE_MOCK_SERIAL_PORTS=false`. Confirm the new production driver's `MotorType` appears in `list_supported_components` with `support_scope` `"installed"` (not `unimplemented` or `test_only`), validate any touched `.pbtxt` with `//config:joshua_validate_config`, and run `test-u22` and `test-u24`.
6. **Catalog eligibility and operator handoff.** Add or update `docs/hardware_catalog/<device>.json` per [hardware catalog guidance](../../../hardware_catalog/AGENTS.md), keeping `integration.status` accurate (`integrated` means the software path exists, not physical proof), and verify with `//tools:hardware_catalog_cli -- --check` and `//tools:hardware_catalog_test`. Hand off physical wiring, flashing, and bring-up under [hardware safety](../../../../AGENTS.md#hardware-safety--read-this-first) and [joshua-guided-integration](../SKILL.md). Software checks never establish physical readiness.
