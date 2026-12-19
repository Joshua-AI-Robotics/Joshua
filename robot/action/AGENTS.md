# Actions

Follow [robot/AGENTS.md](../AGENTS.md), the repository instructions, and shared
coding guidelines. This file owns
the local architecture contract and rules for `robot/action/`.

## Architecture contract

Drivers own motor semantics: command combinations, unit conversion, calibration,
operational limits, and actuator-specific enable/disable behavior. Use board
interfaces/channels resolved by ActionFactory and BoardFactory. Do not depend on
Serial, SOEM, concrete transports, ROS callbacks, or MCP.

Add sibling driver implementations behind ActionInterface and the existing
factory registration table. Keep robot values in protobuf configuration. Preserve
explicit field presence, normalized/native/SI position meaning, invalid-command
rejection before writes, and runtime errors. Shared field validation must not
claim support for a driver-specific command combination.

[ControlGate](interfaces/control_gate.h) owns ordinary disable and latched
stop. Normal disable releases the actuator and preserves an existing
interlock. Only explicit recovery can acknowledge a completed stop. See the
[ROS control lifecycle](../../ros2/AGENTS.md#shared-control-lifecycle).

For STS3215, `hold_position_on_enable: true` requests a measured-position
hold on explicit enable. The driver supplies its operational limits and configured
`move_speed` on each hold enable. The channel restores that speed under the bus
lock, replacing any speed staged before disable. This setting requires a
Feetech bus, single-turn limits and positive configured speed. Omitting it
retains the existing torque-register enable.
The [board contract](../board/AGENTS.md#feetech-write-recovery) describes
the register checks and failure handling.

## Verification

Use factory-backed mock channels and existing motor/factory tests. Check supported
and rejected payloads, units/limits, multiple actuators, enable policy, failure
returns, and teardown. Run affected `//robot/action/...` targets in Docker;
software results do not prove physical completion or stopping.

## Actions

Motor drivers translate configured actuator commands into board-channel operations.
Interfaces, protobuf packets, factories, and drivers live here; board protocol
and byte transport live in their sibling layers. The [contract](AGENTS.md) owns
implementation and test rules.

This code can move physical actuators. Follow the root
[hardware authorization rules](../../AGENTS.md#hardware-safety--read-this-first).
