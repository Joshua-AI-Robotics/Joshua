# Configuration

Follow the repository [AGENTS.md](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `config/`; child directories inherit it unless they add local rules.

## Architecture contract and validation ownership

- All static configuration validation rules belong in
  [validation.cc](validation.cc), exposed through `config::ValidateConfig` in
  [validation.h](validation.h). This includes field ranges, required fields,
  supported combinations, references, node assignments, topics, and resource
  ownership constraints. Keep focused private helpers in that same `.cc` file;
  do not add parallel acceptance policy in driver, factory, ROS 2, launcher,
  UI, or tool directories.
- Keep parsing, validation, and construction separate. `LoadConfig` parses the
  protobuf; `ValidateConfig` checks its semantics; factories and nodes consume
  validated configuration. Launchers, direct node entrypoints, CLIs, and external
  tools must use the same validator instead of defining their own acceptance
  rules.
- Validation must work without hardware. Do not construct drivers, open buses,
  initialize ROS, probe devices, start workers, or modify the config. Filesystem
  metadata reads for resource identity must preserve offline validation when
  the configured device is absent.
- Runtime checks still belong at their operating boundary: device availability,
  negotiated capabilities, command validity, and safe I/O cannot be established
  from configuration alone. Keep those defenses without turning them into a
  second static config-validation path.
- Reject invalid configuration explicitly. Do not silently clamp values, change
  resource assignments, or fall back to another device or implementation.
  Errors should identify the configured component, field, and failed constraint.

## Schema and presets

- Use the existing protobuf schema and `.pbtxt` presets. Reuse a field only when
  its meaning matches; add a field when the requirement introduces a distinct
  concept. Do not introduce a parallel JSON/YAML config, hidden code defaults
  for a particular robot, or tool-specific copies of hardware declarations.
- Define units, valid ranges, and omitted-value behavior in schema comments.
  Use explicit presence when omitted differs from zero or false, and `oneof`
  for mutually exclusive choices. Keep IDs, names, and references unambiguous.
- Preserve protobuf compatibility. Never reuse field numbers or enum values;
  reserve removed numbers and names. Explain changes to defaults or semantics
  and migrate the affected presets and consumers together.
- Use `ai.action_policy.named` for named action replay. `LoadConfig` rejects
  `ai.motor_policy` and `ai.named_action_policy` during parsing and points to
  the replacement field. Comments and string values may contain either name.
- Keep presets focused and reviewable. Start from the nearest relevant preset,
  keep hardware endpoints and operational limits explicit, and avoid unrelated
  formatting or configuration changes. Validation does not establish hardware
  readiness or authorize running a preset.

## Verification

- Cover every new validation rule in [validation_test.cc](validation_test.cc)
  with a valid case, the relevant invalid case, and meaningful boundaries.
  Update affected preset-validation and CLI tests when their contracts change.
  Validate checked-in presets affected by schema or default changes without
  launching Joshua.

The existing validator still delegates some pure checks to board, comm, audio,
and packet helpers. That legacy dependency is not a second authority: new rules
belong in `ValidateConfig`; migrate a helper with its callers and tests rather
than copying it. Config schemas may reference other protobuf declarations;
validation must not gain a runtime device or process dependency. The CLI
inspection target currently bundles factory enumeration separately from pure
validation; preserve that separation.

## Config

The protobuf config is the **single source of truth** for a robot setup. One
`.pbtxt` file describes the whole system — actuators, boards, sensors, AI
policies, simulation backend — and the launcher instantiates ROS 2 nodes from
it. If a value describes a particular robot, it belongs here, not in code.

> A preset may drive **real hardware** whatever it is named and whatever
> `operation_mode` it declares. Read the preset before running it — see the
> hardware-safety section of [AGENTS.md](../AGENTS.md).

## Validate config integrity without launching Joshua

Build `//config:joshua_validate_config` in the development container, then
run the binary with exactly one `--config PATH` argument (or
`--config=PATH`). For example:

```sh
docker compose -f docker-compose.yml -f docker-compose.cpu.yml run --rm -T joshua-u22 bazel run --config=u22 --config=x86-base --@rules_python//python/config_settings:python_version=3.10 //config:joshua_validate_config -- --config /workspace/config/config_preset/so100/teleoperate.pbtxt
```

The command emits one JSON report on stdout with `scope=config_integrity`,
`stage`, `result`, canonical `status_code`, and a limitation that implementation
support and hardware readiness were not checked. Exit 0 means parse and
`ValidateConfig` passed; exit 1 means invalid content or ordinary input
rejection; exit 2 means usage error; exit 3 means internal or output failure.
The input must resolve to a regular file, and reading is bounded to 10 MiB.
Symlinks to regular files work in standalone path mode. Parser failures include
bounded, one-based line and column details in the JSON `message`. The optional
`--config-root-fd FD` mode accepts only a relative reference below an inherited
directory descriptor and rejects symlinks in every component. This command does
not initialize nodes or drivers and does not open any device named by the
config. It retains the current validator behavior, including acceptance of an
empty config.

`//config:joshua_inspect_config` supplies config-free `list_supported_components`
and offline `list_devices`/`describe_device` CLI operations inside Docker.
Its metadata shares implementing factory tables and never invokes their
creators. Device reports show declared configuration with compatibility and
hardware readiness unverified. For hardware models and historical test runs,
read `docs/hardware_catalog/*.json` or run `//tools:hardware_catalog_cli`
(see [hardware catalog guidance](../docs/hardware_catalog/AGENTS.md)). For
step-by-step hardware configuration and integration workflows, follow
[joshua-guided-integration](../docs/skills/joshua-guided-integration/SKILL.md).

## Layout

The mixed Teensy [scalar preset](config_preset/example/teensy_mixed_scalar.pbtxt)
uses `FRAME_STREAM` and one `BOARD_PUBSUB` process for actuator and scalar consumers.
`joshua_wire_scalar_config` selects `board_name`, intrinsic `function_id` and
`period_us`; it does not declare an actuator channel. The firmware catalog must
advertise that exact sensor/schema and period support. Subscriptions require an
explicit aggregate `telemetry_bytes_per_second` reservation. The candidate uses
100 Hz acquisition and 50 Hz latest-value publication; coalescing is observable.

Images advertising configurable watchdogs require explicit
`firmware.communication_watchdog_us` and `target_watchdog_us` (10000..10000000).
`joshua_wire_host_policy.heartbeat_period_ms` must be positive and its period plus
the ordinary-operation budget, polling budget and scheduling guard must be below
the communication watchdog. A reserved internal GET_STATUS maintains communication
and detects faults; it never refreshes targets. The mixed stepper configuration
requires `require_explicit_enable: true`. Startup validation checks one process
per serial bus before opening any device. These configured budgets remain subject
to physical qualification.

- `proto/` — the schema.
  - `robot.proto` — top-level `Robot`; composes the others.
  - `config.proto` — `General`, including `operation_mode`, which the launcher
    branches on.
  - `ai.proto` — inference and policy configuration.
  - `physical_layout.proto` — poses, axes, and frames.
- `config_preset/<robot>/` — checked-in presets, one per robot and task
  (`so100/`, `example/`).
- `config_utils.h` — `LoadConfig`, which opens a `.pbtxt` and parses it into a
  `config::Config`. Parsing only; `config::ValidateConfig` owns semantic acceptance before
  construction. See [validation ownership](AGENTS.md#architecture-contract-and-validation-ownership).

## Responsibilities

- Describe *what* a robot is made of and how it is wired.
- Stay the only place a robot-specific value appears: ports, joint limits, gear
  ratios, servo IDs, topic names, model paths.
- Carry enough structure that an inconsistent setup can be rejected during
  startup through `ValidateConfig`, before constructing hardware resources.

## Non-Goals

- Behavior. How a motor moves is driver logic in [robot/](../robot/AGENTS.md).
- Secrets or machine-local paths. Presets are committed and shared.
- Generated artifacts. Do not hand-edit anything produced by codegen.

## Adding or changing a preset

Follow the [schema, preset, and verification rules](AGENTS.md#schema-and-presets).

## JoshuaWire serial protocol selection

JoshuaWire (JW) `0.2.0` is the sole Joshua protocol. Omitted `protocol`
selects JW for AM243, Teensy 4.1 and ESP32 serial boards. Prefer explicit fields
inside the `Board` entry:

```text
protocol: JOSHUA_WIRE
firmware { min_proto_version: 4 }
```

The semantic release version is `0.2.0`; `min_proto_version` checks the on-wire
revision, which is `4`. JW1 support is removed. Rename explicit
`JOSHUA_WIRE_V2` configs to `JOSHUA_WIRE` and update old minimums to `4`.
JW initializes with a fresh session reset, then
IDENTIFY, paged discovery/dependencies, profile metadata and status reconciliation,
then ACTUATOR.CONFIGURE; initialization leaves channels disabled.
Feetech does not accept this selection. The AM243 TI-demo host path is retired.
See [firmware build instructions](../firmware/AGENTS.md#joshuawire-serial).

### Serial timing

Serial timing belongs in `comm.serial_config`, independently of board identity:

```text
serial_config {
  port: "/dev/ttyUSB0"
  baudrate: 115200
  message_adapter: JOSHUA_WIRE
  exchange_timeout_ms: 100
  post_open_settle_ms: 2000
}
```

The framed JoshuaWire exchange timeout includes queue wait, writing, and receiving
a complete frame. Omitted means 100 ms; explicit values must be 1..INT_MAX
milliseconds. `post_open_settle_ms` is 0..INT_MAX milliseconds, defaults to zero,
and runs once after physical open, before exposing the connection.

All raw, vendor, and framed operations share one nonblocking serial owner.
Optional `serial_config.io_policy` controls its software budgets and admission:

| Field | Default | Meaning |
| --- | --- | --- |
| `read_timeout_ms` | 500 | Total raw read budget, including queue wait |
| `read_idle_timeout_ms` | 100 | Maximum gap while an active raw/vendor read awaits bytes |
| `write_timeout_ms` | 100 | Total send-only or flush budget |
| `transaction_timeout_ms` | 100 | Total CALLER_SIZED write/read budget |
| `max_pending_operations` | 16 | Active plus queued operations, allowed range 1..1024 |
| `max_pending_bytes` | 1048576 | Reserved request plus response bytes, range 1..16777216 |
| `max_transfer_bytes` | 65536 | Request plus response limit per operation, range 1..1048576 and no larger than pending bytes |

All four timeouts must be 1..INT_MAX milliseconds. Progress renews only the idle
budget, never the total deadline. JoshuaWire uses `exchange_timeout_ms` for its
total deadline and no separate idle deadline. Request-only framed requests reserve their
maximum response budget at admission. Oversized/full-queue requests fail before
publication. Raw/vendor partial responses return an error through the existing
interfaces; internal operation results retain actual read/write progress.

Consumers of a physical port must agree on baudrate, settle delay, and effective
`io_policy`, including defaults. Only JoshuaWire users must also agree on
`exchange_timeout_ms`; omitted timeout and explicit 100 ms are equivalent.
CALLER_SIZED and BYTE_STREAM consumers do not select a JoshuaWire timeout.
Preflight checks identical configured paths without opening hardware. At runtime,
resolved device aliases share one owner; conflicts fail before another open.
The last consumer releases the owner. A retained faulted connection is not
silently reopened; release all consumers before creating a fresh generation.

These defaults replace the former fixed raw/vendor timeouts. Configure them for
the device cadence, USB/UART behavior, maximum response size, and scheduling
margin. They are software limits, not measured hardware latency guarantees.
For example, 2520 bytes require about 109 ms of 8N1 wire time at 230400 baud;
raw reads must allow the full scan and gaps between its fragments.

**ESP32 config migration:** the board-specific 2-second sleep has been removed.
For a USB bridge that resets the MCU on open, set `post_open_settle_ms: 2000`
as in the checked-in ESP32 example. Native USB or other links may need a
different value; board type no longer guesses it. The manual JW probe's
`--settle_ms` remains an additional diagnostic wait, not a runtime setting.

### Continuous frame capability (P3a)

`transport_type: FRAME_STREAM` with `message_adapter: JOSHUA_WIRE` selects the
host integration capability for a future shared MCU coordinator. It exposes
`FrameStreamTransport`, rather than `MessageTransport` or `ByteStream`. Existing
board/session consumers and demo presets remain request-only; this capability
alone does not enable sensor streaming or implement the coordinator.

```text
comm_type: SERIAL
transport_type: FRAME_STREAM
serial_config {
  port: "/dev/serial/by-id/<configured-controller>"
  baudrate: 115200
  message_adapter: JOSHUA_WIRE
  frame_policy {
    frame_idle_timeout_ms: 100
    max_reply_frames: 4
    max_notification_frames: 32
  }
}
```

`frame_policy` is accepted only in this mode. Its omitted fields use the shown
software defaults. Partial-frame idle timeout must be 1..INT_MAX milliseconds;
reply and notification capacities must each be 1..256 frames. `io_policy` still
controls physical write time and admission limits; `max_transfer_bytes` must be
at least 96. `exchange_timeout_ms` is rejected: the forthcoming coordinator owns
the complete operation/retry deadline above this duplex link.

All consumers of a physical port must select the same receive mode and effective
policies. A continuous receiver cannot share that port with raw/vendor or
request-only JoshuaWire users, including through path aliases. Frame-mode users
share one lease; exactly one coordinator must consume it. The last lease closes
the receiver. There is no automatic reopen or protocol reset.

Replies have reserved capacity and are returned before notifications. Pending
notifications with the same session/token/function are replaced by the most
recent arrival; when notification capacity is full, the oldest whole notification
is dropped. Counters report both forms of loss. Reply overflow faults the link
and wakes receivers instead of silently losing reply ownership. Profile metadata,
subscription identity, sequence ordering and freshness still require coordinator
validation; a received frame alone is not a usable sensor observation.

## JoshuaWire over EtherCAT

Select `protocol: JOSHUA_WIRE` and `transport_type: MESSAGE_AND_CYCLIC`.
The paired endpoint supplies CoE management plus correlated PDO target/feedback;
`CYCLIC` alone is rejected; the legacy TI-demo host path is retired. Endpoint facts belong in
`comm.ethercat_config`; do not add `am243_config` to a JW board.

The complete [AM243 JW EtherCAT example](config_preset/example/am243_jw_ethercat_demo.pbtxt)
configures one software-only STEP_DIR channel and a Float32 position-command
subscriber on `am243_jw_joint_1/position`. Replace `ethercat0` with the intended
NIC and confirm `slave_index` before running: this preset opens a real bus.
It requires the separate `jw` or `jw-soes` EtherCAT firmware; the default
UART/TI echo image is incompatible. The current AM243 channel does not drive
STEP/DIR GPIOs. Its timing values are illustrative and require qualification
on the intended hardware.

All seven timing fields are required, positive and at most `INT_MAX` microseconds.
The cycle must exceed `process timeout + max(state timeout, mailbox-step budget)
+ scheduling guard`. Operation/response timeouts must exceed one cycle. Runtime
mailbox transfers span multiple cycles; these checks establish budget consistency,
not hard-real-time feasibility. `response_timeout_us` bounds each adapter exchange,
including its queue wait. It is not a firmware watchdog setting.

For the software-only bring-up example, build the separate
[AM243 EtherCAT artifact](../firmware/am243/joshua_dual_transport/AGENTS.md#opt-in-jw-ethercat-profile)
with deliberately explicit watchdog intervals, e.g. command progress 2000000 µs
and target freshness 1000000 µs as used by the native integration test. These are
not motor-safety recommendations. Watchdog intervals are not advertised in the
current descriptor; confirm the flashed artifact's settings and account for
management latency before enabling. The host does not replay old targets to
feed watchdogs: fresh SET_TARGET calls are required while enabled.

An optional `pdo_region` contains all four `output_offset_bytes`,
`input_offset_bytes`, `output_size_bytes`, `input_size_bytes` values. It is an
exact assertion against discovery, not permission to reinterpret another slave's
bytes. JW requires 112-byte input/output regions. Without it, discovery supplies
offsets. Legacy `am243_config`, `am243_ethercat_config` and `MOTOR_TI_DEMO`
are rejected with migration errors. Their protobuf names/numbers remain allocated
for diagnostics; they are not executable compatibility paths. The old TI-demo
preset was removed, not silently converted to a different firmware protocol.

Every discovered slave must pass the JW descriptor/mapping check before the bus
enters OP, including unused slaves (which remain on stop images). Duplicate board
claims on a slave and mixed timing/protocol policies on a NIC are rejected.
Consumers of one NIC must run in one node process. The factory caches one master;
board teardown releases only its endpoint, and the last lease closes the bus.

The example timing budgets are illustrative, not a qualified production policy.
Account for the [master-side NIC timing limitation](../robot/comm/ethercat/AGENTS.md#known-master-side-nic-timing-issue)
and qualify deadlines on the intended host and slave hardware.
Initialization does not flash firmware. The preset is covered by parsing and
semantic validation tests, which do not open hardware.

## Sensor configuration

Each `single_perceptions` entry declares `sensor_name`, `sensor_type`, and one
concrete config: `opencv_config` for `IMAGE`, `lds01_config` for `RANGE_SCAN`, or
`sts3215_encoder_config` for `POSITION`. Sensor names also identify output
perception packets. Legacy `perception_type` and `camera`/`encoder`/`lidar`
wrappers are no longer accepted.

For example, position feedback references a configured board channel:

```text
sensor_name: "joint_1"
sensor_type: POSITION
sts3215_encoder_config { board_name: "arm_bus" channel: 1 }
```

The board owns serial settings and servo IDs. Position readings retain the
channel's native units; the old encoder operational limits were unused and are
not part of the new sensor config. Actuator limits remain configured separately.
OpenCV keeps its camera index and image settings in `opencv_config`; LDS01 keeps
its transport settings in `lds01_config.comm`.

For USB cameras, prefer `opencv_config.device_path` with a stable V4L2 link from
`/dev/v4l/by-id/`. For example, in your local preset:

```text
opencv_config {
  device_path: "/dev/v4l/by-id/<camera-usb-id>-video-index0"
  width: 640 height: 480 fps: 30 fourcc: "MJPG"
}
```

Replace the placeholder with the link for your camera's capture interface. A
nonempty `device_path` takes precedence over numeric `id`, including when the
driver reopens after a disconnect. If that path is unavailable, capture fails;
it never falls back to another camera. An omitted or empty path preserves
numeric-index behavior. Cameras with identical USB identities need
`/dev/v4l/by-path/` links and fixed USB ports instead. Keep actual identifiers
in private runtime presets rather than committed examples.
Camera pixel format (`opencv_config.fourcc`) must contain exactly four characters
supported by the camera, such as `MJPG` or `YUYV`.

Use standalone `POSITION_PUBLISHER` and `ACTUATOR_SUBSCRIBER` for independent
buses. For a shared bus, follow the [board configuration](#shared-board-runtime).
The `teleoperate` preset reads a separate `leader_bus` on `/dev/ttyACM1`, while
the follower actuators use `/dev/ttyACM0`. Its leader publishers and follower
subscribers share `sts3215_servo_<joint>/position` topics, carrying native
position values as `Float32` commands directly between the two nodes.
Preset tests validate declared dependencies and serial-port ownership without
opening hardware.
For locally present serial devices, ownership and timing checks resolve path
aliases using filesystem metadata, consistently with the runtime factories.
Absent devices use normalized paths so offline validation remains available;
aliases with missing targets cannot establish that two paths name one device.

Serial `MESSAGE` communication requires an explicit
`serial_config { ... message_adapter: CALLER_SIZED }` for vendor drivers,
or `message_adapter: JOSHUA_WIRE` for Joshua-owned MCU firmware. ESP32, Teensy
and AM243 serial presets select the current revision-4 engine and firmware. Existing external serial MESSAGE configs must add this field;
there is no implicit framing choice. `BYTE_STREAM` leaves it unspecified.
`exchange_timeout_ms` applies only to `JOSHUA_WIRE`; fixed-length transactions
use `io_policy.transaction_timeout_ms` and `read_idle_timeout_ms`. See [communication](../robot/comm/AGENTS.md) for
transaction and receive-ownership contracts.

`config::ValidateConfig` in [validation.h](validation.h)
accepts the full `config::Config` and orchestrates separate checks for node assignments,
board/channel references, serial settings, and bus ownership. These checks use
resource dependencies rather than sensor measurement types. A sensor can
require board channels, direct communication, both, or neither. Sensor config
checks and dependency extraction are separate private helpers in that module.
Adding a driver updates those helpers; the shared resource checks
remain independent of sensor types. Factories keep defensive construction checks
for direct callers, without depending on the validation module.
For sensors with outputs, match `IMAGE`, `RANGE_SCAN`, `POSITION`, and `AUDIO`
to `CAMERA_PUBLISHER`, `LIDAR_PUBLISHER`, `POSITION_PUBLISHER`, and
`AUDIO_PUBLISHER`, respectively. `BOARD_PUBSUB` accepts board-backed `POSITION`
and `SCALAR` and is the only node for scalar output. Each node ID has one type.

Position publishers and actuator subscribers select compiled ROS message types
using the existing `ros2_data_type` field. No field mappings are required.
See [typed ROS messages](../ros2/AGENTS.md#typed-position-and-actuator-messages)
for supported types, fixed conversion rules, JointState units and names, and
hardware/model constraints. Unsupported message/driver combinations are rejected
before hardware initialization; existing Float32 presets remain compatible.

## Actuator motion packets

Trajectory actions use `action { joint { joint_name: "sts_motor_1" position: 2004 } }`.
`JointCommand` replaces scalar and complex action packets. Native units remain
the default, preserving existing config limits and numeric topic values. See
[packet contracts](../ros2/utils/packet_parser.md) for SI units, driver capability
limits, torque-enable presets, and migration details.

ROS endpoints contain only their topic string and `ros2_data_type`. The selected
node defines the interpretation: actuator scalar position topics use native units,
while JointState uses SI and selects the configured actuator by message name.
Position encoding remains inside JointCommand for internal consumers. Scalar
producers must convert normalized outputs before publishing.

### JoshuaWire host coordinator policy

For a Joshua `FRAME_STREAM` board, `joshua_wire_host_policy` configures the shared
protocol queue. It is rejected on request-only/vendor boards. Omitted optional
fields resolve to these software defaults:

| Field | Default | Bound / meaning |
| --- | --- | --- |
| `operation_timeout_ms` | 200 | Queue plus all exact-byte attempts, 1..INT_MAX |
| `attempt_timeout_ms` | 50 | One write/reply attempt, no larger than operation budget |
| `polling_timeout_ms` | 40 | Total polling budget, no larger than operation budget |
| `max_attempts` | 2 | 1..4, identical IDs/bytes only |
| `max_pending_operations` | 16 | 1..1024 ordinary operations, including active |
| `max_pending_bytes` | 4096 | 192..1048576 reserved request plus maximum reply bytes |
| `max_priority_burst` | 8 | 1..1024 before considering lower priority with sufficient slack |
| `scheduling_guard_ms` | 1 | Positive scheduling margin, at most INT_MAX |
| `max_notifications` | 32 | 1..256 diagnostic latest raw envelopes |
| `max_streams` | 16 | 1..255 shared subscriptions (P3c) |
| `telemetry_bytes_per_second` | 0 | Explicit aggregate complete-frame reservation; zero prevents subscribing |

ESTOP has an independent single admission slot. All MCU handles must agree on
effective policy, including defaults. Polling fairness requires enough deadline
slack; admission and deadlines report overload instead of promising an infeasible
workload. Physical control/stop latency and telemetry capacity still require P6
qualification. Runtime board/perception integration follows in P5.

## Shared board runtime

Assign actuator and sensor entries sharing a bus the same node ID and
`node_type: BOARD_PUBSUB`. Board-backed steppers require `require_explicit_enable: true`
in this node.

Migrate all `MCU_BUS`, `DEVICE_BUS`, or `BOARD_NODE` entries on the bus together, preserving
the shared ID, board references and topics. Replace the old executables with
`ros2/board_pubsub`. Update private service paths to use `board_pubsub_<id>` in
place of `mcu_bus_node_<id>`, `device_bus_node_<id>`, or `board_node_<id>`. The protobuf value
for `BOARD_PUBSUB` is 9.

## Control policy

Set `actuator.control_policy.initial_source` to a subscription's `source_id`
(default `default`). Source IDs are lowercase ROS identifiers up to 64 characters.
`command_timeout_ms` defaults to 1000. Optional `max_input_age_ms` requires
JointState motion stamped in the receiver's ROS clock domain. Both intervals
must be positive when set. See the [actuator lifecycle](../ros2/AGENTS.md#shared-control-lifecycle).

## Observation metadata and packet output

`observation_policy.stale_after_ms` sets the receipt freshness limit (default
1000 ms). Set `frame_id` when the calibrated frame is known. For atomic
recording, select `observation_packet: true` with `UINT8_MULTI_ARRAY` on
supported publishers. See [observation outputs and timestamps](../ros2/AGENTS.md#sample-identity-clocks-and-recording).

## C++ ROS logging

`general.ros2_log_mode` selects `ROS2_LOG_BOTH` (default), `ROS2_LOG_ROS`, or
`ROS2_LOG_GLOG`. It controls C++ node `JOSHUA_LOG` calls; Python and direct driver
logging are unchanged. See [logging behavior](../ros2/AGENTS.md#c-node-logging).

## Host digital GPIO

`HOST_GPIO` uses `host_gpio_config` with an exact `profile_id`/`profile_version`
and named `pins`, each with a purpose, physical header position or qualified
signal, direction, polarity and optional bias. Outputs require explicit logical
`initial_value` and `shutdown_value`. The board API exposes digital pins separately
from motor channels. Offline validation rejects pin conflicts (including aliases
and different board names), power/ground/reserved pins and unsupported policies.

See the [GPIO API and profile guide](../robot/board/host_gpio/README.md),
[Pi 5 board example](config_preset/example/pi5_gpio.pbtxt) and
[Orin Nano P3768 example](config_preset/example/orin_nano_gpio.pbtxt).
These board-only examples do not launch a digital ROS node; device drivers use
`BoardFactory::GetOrCreate` and `OpenDigitalPin`. Creating the board acquires real
GPIO lines and applies initial output values. Host boards omit `comm`, firmware and protocol. Motor channels require the
explicit software STEP/DIR mode described in the host guide.

## ROS 2 discovery across computers

Set `general.ros2_network` to configure discovery before Joshua initializes ROS.
For example, on the computer that needs to discover a peer at `192.0.2.20`:

```protobuf
general {
  # Keep the preset's existing operation_mode and other settings.
  ros2_network {
    domain_id: 0
    discovery: STATIC_PEERS
    peers: "192.0.2.20"
    participant_scan_count: 32
  }
}
```

Use the other computer's actual LAN address in each preset. Each computer runs
its own preset and local nodes. Reserve addresses in DHCP so peer addresses stay
stable. Both sides need the same domain, compatible topic types and QoS, and
reachable UDP ports. This config does not deploy processes to another computer.

| Setting | Behavior |
|---|---|
| Block omitted / `INHERIT` | Preserve existing discovery environment. An explicitly supplied `domain_id` still overrides `ROS_DOMAIN_ID`. |
| `AUTOMATIC` | Fast DDS discovery on the local subnet; requires multicast between computers. |
| `LOCALHOST` | Fast DDS discovery restricted to this computer. |
| `STATIC_PEERS` | Fast DDS unicast discovery to the configured IPv4 addresses and loopback, without multicast discovery. |
| `domain_id` | Optional, 0–101. If omitted, inherit `ROS_DOMAIN_ID`, defaulting to 0. |
| `participant_scan_count` | Static peers only; default 32, range 1–120. Probe participant IDs from zero through count minus one on each host. Domain 101 allows at most 54 to avoid Linux's default ephemeral ports. |

Managed modes require `rmw_fastrtps_cpp`; `INHERIT` also permits other middleware.
Peers must be unicast IPv4 addresses. Hostnames, IPv6, and discovery servers are
not supported by managed modes. Empty peer lists and incompatible settings fail
before node construction. An unavailable peer does not block launch.

Explicit settings override the corresponding domain and localhost environment
variables. Conflicting `RMW_IMPLEMENTATION`, `ROS_DISCOVERY_SERVER`,
`ROS_SUPER_CLIENT`, `ROS_STATIC_PEERS`, or DDS profile files produce an error
asking you to unset the variable or select `INHERIT`. Identical inherited Joshua
profiles are reused. Generated profiles live until their owning launcher or
standalone C++ node exits. Python nodes launched by `NodeManager` inherit its settings.
Configure external ROS tools separately in their own environment.

Participant IDs belong to DDS processes/contexts, not Joshua `node_id` values.
Include ROS CLI processes in the scan range. Ports follow Fast DDS's standard
mapping (`7410 + 250 * domain_id + 2 * participant_id` for discovery); changing
the domain or scan range regenerates the profile. The scan range determines
which remote participants can be contacted, not the maximum number of nodes
Joshua will launch.

## MCU pin-source wiring

Teensy 4.1 and ESP32-DevKitC V4/WROOM-32 accept an optional board-level
`pin_profile { id: "pjrc/teensy41" version: 1 }` or
`espressif/esp32-devkitc-v4-wroom32`. Each STEP/DIR channel can use:

```text
step_dir { max_pulse_rate_hz: 1000 }
step_dir_wiring {
  step { signal: "LEFT.GPIO2" }
  direction { firmware_pin: 3 }
  enable { connector: "LEFT" header_pin: 6 }
}
```

Teensy `LEFT`/`RIGHT` are component-side outer headers with USB at the top;
positions 1..24 count from the USB end. ESP32 uses the documented J2/J3
positions 1..19. Explicit native zero is valid. Resolution validates output
capability, reserved pins, and ownership, then sends the existing numeric
JoshuaWire configuration; firmware framing is unchanged. Mixing named wiring
and legacy numeric pin fields is rejected. Existing numeric-only presets remain
valid without a profile. These profiles claim only the listed connectors, not
underside, USB-host, Ethernet or internal pads.


### Named board peripherals

Host GPIO boards also accept `Board.peripherals` entries with `name`, `purpose`
and exactly one `pwm`, `spi`, `i2c` or `uart` configuration. Pin references use the
same source catalog as digital GPIO. Validation resolves the entire board before
I/O and rejects pin/channel collisions. See the [host API and settings](../robot/board/host_gpio/README.md#pwm-spi-i2c-and-uart).


MCU `Board.peripherals` additionally require `pin_profile` and unique
`function_id` 192..199, matching the explicit peripheral firmware artifact.
Linux device/controller selectors are omitted on MCU; `bus_index` selects the
native SPI/I2C/UART port. Named GPIO uses the digital operation. Pin capabilities,
fixed Teensy signal routes, reserved ESP32 pins, bus compatibility and timer
frequency are checked offline before serial acquisition. MCU inputs require an
explicit bias; `AS_IS` cannot preserve a previous unknown native pull setting.
Examples: [Teensy](config_preset/example/teensy_peripherals.pbtxt) and
[ESP32](config_preset/example/esp32_peripherals.pbtxt). See the
[host API](../robot/board/joshua_wire/AGENTS.md#named-mcu-peripherals) for execution
limits, reference artifact timing and pending qualification.
