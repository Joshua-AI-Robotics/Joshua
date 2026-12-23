# ROS 2

Follow the repository [AGENTS.md](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `ros2/`; child directories inherit it unless they add local rules.

## Architecture contract

Component nodes own their ROS configuration, callbacks, publication state, and
component lifecycle. They use the existing factories for hardware and the shared
node runner for process setup, executors, error boundaries, and cleanup.
Factories, board/transport owners, and drivers retain their existing contracts;
ROS adapters do not open a second connection to a shared bus. Component nodes
may host multiple configured devices and outputs.

Dependencies flow from nodes to configuration, robot interfaces/factories, and
ROS utilities. Hardware implementations remain under `robot/`. Reuse topics,
services, actions, QoS, diagnostics, logging, and rosbag2 before adding parallel
infrastructure. Keep sensor-specific behavior in its component node or driver.

## Component source layout and shared utilities

- Keep each managed component node's complete class and implementation in one
  canonical `.cc`, with a direct include of `ros2/node_runner.h` and a
  `JOSHUA_MAIN` entrypoint calling `ros2_utils::RunNode<Component>(...)`.
  Build that source directly with `ros2_cpp_binary`.
- Do not create node headers, forwarding main files, node inheritance for reuse,
  or a generic node that hides a component's behavior. Existing split nodes
  migrate when their implementation is changed.
- Focused shared utilities may have headers and libraries when multiple callers
  need a stable contract and no existing utility owns it. State the concrete
  callers and responsibility in the PR. This exception does not allow moving a
  node class to a header or adding another executor, driver owner, or runtime.
  [ActuatorCommands](utils/actuator_commands.h) shares command handling between
  the standalone and mixed nodes on their caller-owned ROS node.

## Initialization, acquisition, and shutdown

A change that moves acquisition to a worker must meet the
[perception backend contract](../robot/perception/AGENTS.md#perception-backend-contract)
before starting that worker. The component owns acquisition scheduling and
sample state where the driver does not already provide a cache. Reuse the
coordinator cache for MCU scalars; preserve audio's chunk flow. Each physical
source has one acquisition owner shared by its configured output topics.

Name one owner for each driver's initialization, recovery, and teardown. Report
whether an initialization error aborts startup or leaves a registered unhealthy
source for bounded retry; camera recovery must reapply the configured settings.
A factory must not silently initialize a driver that the node initializes again.

Choose and test the scheduling contract explicitly. The baseline is the target
branch's behavior at the recorded commit. At `a1eef5dc`, each camera and position output
read in its own RobotTime callback. The node now shares one RobotTime-scheduled
acquisition at the maximum configured output rate.
For example, 10 Hz and 30 Hz outputs can produce 40 read attempts versus 30
shared acquisitions per second. State sample sharing, skipped periods,
RobotTime pause/jump behavior, and timestamp/freshness clock domains separately.
Publication must retain the [RobotTime contract](../docs/ROBOT_TIME.md).

Use `joshua::StartWorker` and ensure completed member records or rollback guards
own cleanup if a later device, timer, or worker fails to construct. The destructor
of an incompletely constructed node does not run. Reserve worker storage before
starting threads and install join guards before any later throwing operation.
Normal shutdown stops admission, requests supported read cancellation, joins
workers, then releases drivers and shared resources in owner order. Never detach
a worker that can still access node memory.

## Hardware-free real-node tests

Compile the actual `.cc` in a narrowly visible, `testonly` target with only the
entrypoint excluded. Tests include that implementation, inject a test source or
use factory-backed mock boards/PTYs, and execute real callbacks in a ROS executor.
Do not create a production node library or duplicate the implementation for tests.
See [camera_publisher_test.cc](camera_publisher_test.cc),
[actuator_subscriber_test.cc](actuator_subscriber_test.cc), and the test-source
targets in [BUILD](BUILD).

Keep [board_pubsub_stop_test.cc](board_pubsub_stop_test.cc)'s actual stop-service tests and the
[PTY mixed-binding test](../robot/board/joshua_wire/mixed_binding_test.cc).
New acquisition code needs a controlled blocked read while health/stop callbacks
remain responsive, cancellation and join within a declared deadline, stale/error
reporting, clock pause/jump and multi-rate cases, and rollback when a later source
or worker creation fails. Test the cancellation contract itself; moving I/O off
the executor is not evidence of bounded teardown. Unsupported cancellation needs
a separate supervised-process escalation test, with its limitation stated.
Use [perception_nodes_test.cc](perception_nodes_test.cc) for acquisition and
rollback, and [perception_shutdown_test.cc](perception_shutdown_test.cc) for
supervised shutdown during a stuck capture.

Run changed targets and the canonical test services from the root instructions.
No real camera, serial port, NIC, or physical actuator is needed for these tests.

ROS 2 Nodes and Utilities
-------------------------

Implementation rules, node source layout, acquisition/lifecycle contracts, and
the real-node testing pattern live in [AGENTS.md](AGENTS.md).

`utils/actuator_commands.h/.cc` shares command handling between the standalone
actuator and shared board nodes. Both nodes derive directly from `rclcpp::Node`.
One utility instance retains every actuator and subscription matching its node ID.

Process runtime and failure handling
------------------------------------

Managed C++ node entrypoints use `JOSHUA_MAIN(argc, argv)` from
`utils/joshua_runtime.h`. The macro generates a guarded `main()` and delegates
the written body to an ordinary function. It covers argument parsing, clock and
node initialization, and callbacks executed by the node's executor. Direct
`RunNode<T>()` calls use the same guard; nested runners reuse the outer boundary.

```cpp
JOSHUA_MAIN(argc, argv) {
  return ros2_utils::RunNode<PositionPublisher>(argc, argv, "position_publisher");
}
```

`RunNode<T>()` validates the config, calls `JoshuaInit(config)` to install the
process clock, constructs the node, registers its executor, and notifies the
launcher of readiness. A finite executor wait also observes worker failures.
Nodes that request multiple executor threads keep ROS callback-group scheduling
and guard each executor worker. This keeps MCU stop callbacks concurrent with
ordinary work while reporting worker exceptions through the process runtime.
`rclcpp` handles shutdown signals through its handler thread; the shutdown
callback requests cancellation of ordinary serial waits.

On exit the runner cancels ordinary work, releases executor/node resources,
tears down the board cache, releases communication resources and their workers,
and shuts down the ROS context. If ROS already received a shutdown signal its
context may have stopped first. Cleanup catches and reports failures while
continuing to other resources. It cannot make a throwing C++ destructor safe
from outside that destructor; device destructors use the shared `RunCleanup()`
boundary themselves.

Use `joshua::StartWorker(name, callback)` for owned worker threads, and join them
from their owner. A worker exception reports failure and requests process
shutdown; it never escapes the thread entrypoint. Unexpected callback/clock
exceptions propagate to the process guard. Expected device errors continue
through status returns. A cleanup failure preserves a nonzero process result.
Diagnostics do not depend on RobotTime.

Cleanup scopes allow best-effort stop commands after ordinary waits have been
cancelled. Serial commands use steady elapsed deadlines; a hung device can
require the launcher's bounded SIGTERM/SIGKILL escalation. Teardown
is an attempt, not an acknowledgement that a device physically stopped.

Standalone Xbox publishing accepts an optional preset path before ROS options;
without it `JoshuaInit()` uses protobuf clock defaults, including the documented
startup fallback. No Python RobotTime implementation is introduced. See
[`NodeManager`](../launcher/node_manager/AGENTS.md) for process ownership and
readiness limitations.

Overview
--------
`ros2/ros2_type_resolver.py` centralizes ROS 2 type handling for the codebase.
It provides:
- Type resolution from enum or string to Python classes
- Canonical type-string extraction from message instances
- A reverse lookup to a simple mapping key (e.g., "IMAGE", "IMU")
- Helpers to add canonical fields to rows during post-processing
- A high-level `build_entry_for_message` that constructs one dataset row

Main APIs
---------
- `resolve_message_class(ros2_type: str, enum_value: int) -> Any`
- `resolve_message_class_from_enum(enum_value: int) -> Any`
- `get_ros2_type_string_from_enum(enum_value: int) -> str`
- `get_ros2_type_name(msg: Any) -> str`
- `get_ros2_mapping_key(ros2_type: str) -> str`
  - Reverse lookup from fully-qualified type (e.g., `sensor_msgs/msg/Image`) to key (e.g., `"IMAGE"`)
- `add_post_process_feature(base_entry: dict, ros2_type: str, value) -> dict`
  - Applies canonical field naming (e.g., IMAGE/COMPRESSED_IMAGE -> `image`)
- `build_entry_for_message(base_entry: dict, ros2_type: str, msg, bridge=None) -> dict`
  - Single entry construction with fast paths for images and a generic fallback

Mapping
-------
`ROS2_TYPE_MAPPING` defines supported types and their canonical keys. The reverse mapping powers `get_ros2_mapping_key` to drive fast-path logic for known types.

Fast paths
----------
- Images (`sensor_msgs/msg/Image`, `sensor_msgs/msg/CompressedImage`):
  - Decoded with a lazily managed `CvBridge` instance
  - Added to the row as `image` (numpy)
- Generic types:
  - Converted via `rosidl_runtime_py.convert.message_to_ordereddict` and merged into the row

Extend the resolver
-------------------
1) Add new types to `ROS2_TYPE_MAPPING` if missing.
2) Extend `add_post_process_feature` to produce canonical field names for those types (e.g., map all scalar std_msgs to a single `"value"` field).
3) Extend `build_entry_for_message` to add a specialized path (decode/transform) before falling back to the generic dict conversion.

Usage with DataStore
--------------------
`ai/train/data_store.py` calls:
```python
row = build_entry_for_message(base_entry, msg_type, msg)
```
- `base_entry` supplies stable metadata (`topic`, `timestamp`)
- `msg_type` is the fully-qualified ROS 2 type string
- The resolver returns the final row with any type-specific fields

Notes
-----
- The resolver assumes a single consistent type per topic (ROS 2 convention).
- It is safe to call from streaming/generator code paths; `CvBridge` is instantiated lazily and reused.

Sensor ownership
----------------

Each standalone sensor node owns one independent source and can publish multiple
topics. [Config validation](../config/AGENTS.md) enforces this before node
construction. Each camera gets its own process, so a libcamera driver can own
its CameraManager. One position node can read multiple STS3215 channels on the
same bus. Shared boards keep their own command and feedback lifecycle.

Position publishing
-------------------
`position_publisher.cc` is the standalone node for `POSITION_PUBLISHER` entries.
It reads sensors and publishes their values using the configured message type.
`actuator_subscriber` only receives action commands and executes them; it does not
host sensor publishers. Use `BOARD_PUBSUB` for commands and board-backed feedback
on one bus, including mixed JoshuaWire scalar/actuator setups.

## Shared board runtime

[`BoardPubSub`](board_pubsub.cc) runs actuator commands and board-backed position
or scalar feedback in one process. See the [configuration and migration
guide](../config/AGENTS.md#shared-board-runtime). The [mixed Teensy
preset](../config/config_preset/example/teensy_mixed_scalar.pbtxt) declares real hardware.

Position, camera, lidar, audio and Xbox publisher callbacks use
`utils/robot_timer.h` with double-second RobotTime deadlines. The executor polls
those deadlines; a paused RobotTime pauses publication. Missed periods are
skipped. Camera and lidar publication callbacks read the latest sample. See
[publisher timers](../docs/ROBOT_TIME.md#publisher-timers) for clock-jump behavior.
The old `encoder_publisher` executable and `ENCODER_PUBLISHER` node type have
been removed; use `POSITION_PUBLISHER` for standalone position sensors. Topic
names and Float32 position values are unchanged.

Typed position and actuator messages
------------------------------------

The nodes select **compiled C++ message types** using `ros2_data_type`. Fixed
conversions and the typed publisher/subscriber factories live in
`utils/packet_parser.cc`. There are no field paths, runtime introspection,
message templates, or changes to the config schema. `position_publisher.cc`
contains the complete node, with no separate position-publisher header.

| Message type | Fixed contract |
|---|---|
| FLOAT32, FLOAT64, signed/unsigned 8/16/32/64-bit integers, BYTE, CHAR | `data` contains one native-unit value. |
| Corresponding numeric MULTI_ARRAY types | Exactly one contiguous value in `data`; no joint-index inference. |
| JOINT_STATE | Publisher emits one named joint's position in radians with host receipt Unix time. Subscriber selects `actuator_name` from `name` regardless of array order. |
| BOOL | Subscription only: torque-enable gate for STS3215 or stepper drivers. |
| Other types (Image, Pose, String, etc.) | Rejected: no defined position/command conversion. |

For a different scalar wire type, change only the enum:

```text
publishers {
  ros2_data_type: FLOAT64
  topic: "elbow/position"
  publish_rate_hz: 30
}
subscriptions {
  ros2_data_type: FLOAT64
  topic: "elbow/position"
}
```

Scalar/array command topics retain `/<actuator_name>/position`, `/speed`, or
`/torque`. Current drivers do not implement `/dc`; validation rejects it.
The actuator node interprets scalar/array positions as native units and JointState
as SI. Subscriptions contain only topic and message type, not actuator encoding.
Normalized scalar producers must convert before publishing.
Both endpoints must use the same wire type; Float32 and Float64 do not match.

JointState command topics use `config.topic()` directly and can have any valid ROS
topic name. The message's `name` array selects `actuator_name`; no synthetic
`/position` topic is constructed. Names must be nonempty and unique. Each numeric
array must be empty or match the names array, all supplied values must be finite,
and at least one of position, velocity, or effort must be present.

The decoder emits `ActionPacket.joint`, retaining optional double-valued
position, velocity, and effort in SI units (rad, rad/s, N*m for revolute joints;
m, m/s, N for prismatic joints). An omitted value is distinct from zero. It also
preserves the selected joint name, `header.frame_id`, and the source timestamp in
`ActionPacket.timestamp` as double RobotTime seconds. Nanoseconds must be below
1e9; zero and negative source times are retained within double precision.
Metadata alone does not schedule execution or trigger coordinate transforms.
Source-age enforcement is opt-in through the control policy described below;
its ROS clock relationship must be established separately.

`ActionPacket.joint` is the motion payload for every actuator. Optional position,
velocity, and effort distinguish omission from zero. `position_encoding` selects
`POSITION_NATIVE` (default), `POSITION_SI`, `POSITION_NORMALIZED_ZERO_ONE`, or
`POSITION_NORMALIZED_MINUS_ONE_ONE`. The separate `units` field applies only to
velocity and effort: NATIVE preserves existing driver settings; SI means physical
velocity and effort. JointState sets SI position encoding and SI velocity/effort
units explicitly, preserving joint name, frame, timestamp, and supplied fields.

STS3215 and stepper support native position/velocity combinations and SI
position-only commands (radians converted to ticks/degrees). They reject effort;
use presets to enable/disable torque. The legacy TI demo motor driver is retired;
AM243 examples use the stepper driver over JoshuaWire. Drivers validate the entire payload before writes. Channel failures are returned; a
multi-field command is not a transactional hardware operation.

Scalar topics retain native values: `/position` maps to position, `/speed` and
`/velocity` to velocity, `/effort` to effort. Legacy `/torque` on STS3215/stepper
maps to enable/disable presets. `/dc` remains unsupported by runtime motor drivers. The standalone Pybricks tool defines
native effort as duty percent and requires it to be sent alone.

Normalized positions map through configured operational limits once, then become
POSITION_NATIVE before driver execution. Nonfinite/out-of-range input and invalid
limits are rejected, never clamped. Native and SI positions are left for drivers.
Position encoding does not normalize velocity or effort.
Header metadata does not imply scheduling, clock synchronization, or transforms.

Position feedback still publishes one named position per sensor (using
`sensor_name`), converted to radians with the original RobotTime acquisition
timestamp. It does not fabricate velocity or effort. Use an aggregator for
synchronized multi-joint feedback.
Device zero references are retained; URDF offsets and mechanical calibration
are not inferred.

Camera and lidar publishers also preserve packet timestamps in double seconds.
ROS conversion checks range and rounds the fractional seconds to nanoseconds; see
[robot time](../docs/ROBOT_TIME.md#acquisition-timestamps-and-ros-conversion).

Hardware and downstream constraints
----------------------------------

The shared C++ runner (`RunNode<T>` in `node_runner.h`) loads and validates the
full config before constructing a node, including when launched directly without
`NodeManager`. Position and actuator constructors rely on that shared check.
Config validation rejects invalid subscription settings before hardware
initialization. JointState field and driver capability checks run on each command.
Conversions reject non-finite values, overflow, underflow to zero, fractional integer feedback, and integer commands that lose precision
when converted to the internal float API. Float64 input still rounds to float;
a wider ROS type does not add sensor or driver precision. Driver limits and
board-level range checks continue to apply. Teardown runs once per actuator,
even when it has several subscriptions.

| Boundary | Mitigation / next step |
|---|---|
| Legacy packets and drivers use float | Scalars retain checked conversion to float. JointCommand preserves double precision until checked driver conversion; hardware precision is unchanged. |
| Hardware units and register widths vary | Retain device validation and native quantization. Implement JointCommand conversion and capability checks in each driver; reject unsupported fields before writes. |
| STS3215/stepper torque is enable/disable | Never map JointState physical effort to these gates. Reject effort; Bool remains restricted to enable gates. |
| Inference still produces FLOAT32; trajectory supports FLOAT32 and JOINT_STATE | JointState waypoints require SI values and preserve optional fields. Driver capabilities still apply; changing the wire type does not add velocity/effort control. |
| Dataset message types/shapes can change | Update dataset/model expectations and keep topic types stable during recording. |
| Multiple command sources can target a device | Configured source IDs share the actuator control gate; independent publishers on one source topic still require external coordination. |

Tests cover typed pub/sub, conversion failures, named-joint selection and units,
and shared runner validation. No hardware is required.

## Camera publishing

`CAMERA_PUBLISHER` keeps configured image topics registered when a camera is
temporarily unavailable at startup. It retries initialization with a one-second
backoff measured by `joshua::RobotTime()` and reads frames only after
initialization succeeds. Clock corrections can shorten or extend the retry wait.
A capture failure closes the failed session and uses the same initialization
path to reopen it, reapplying the configured pixel format, dimensions, and FPS.
Invalid camera syntax fails preflight; invalid arguments from a backend remain
visible in observation health without repeated opens. The shared
config validator and OpenCV driver both check the required four-character pixel
format before opening a device.

Each camera worker owns capture and retry. Unexpected acquisition exceptions
propagate through `joshua::StartWorker()` and trigger process shutdown.

The OpenCV backend uses two capture buffers so the next frame can remain queued
while the previous one is read. The
[Sunplus 1080p preset](../config/config_preset/example/sunplus_spca2281_1080p.pbtxt)
requests 1920x1080 MJPG at 30 FPS. Use an optimized Bazel build (`-c opt`) when
qualifying frame rate and measure received frames; the configured rate alone
does not establish delivered performance.

`//ros2:camera_publisher_test` verifies startup recovery, retry backoff, frame
delivery and timestamps, shared acquisition across topics, exception reporting, and
reinitialization after read failures using fake camera sources and a virtual
retry clock. It opens no physical devices.

## C++ node logging

C++ nodes and utilities use `JOSHUA_LOG(INFO) << message` (also DEBUG, WARNING,
ERROR and FATAL). The wrapper preserves the call site's file, line and function,
and uses the actual ROS logger name, including node remapping. Configure via:

```protobuf
general { ros2_log_mode: ROS2_LOG_BOTH }
```

BOTH is the protobuf default: glog writes to stderr and ROS writes to `/rosout`
and its configured file logger. ROS console output is disabled process-wide in
this mode, including ROS library console diagnostics, to avoid duplicate output.
`ROS2_LOG_ROS` uses normal ROS destinations; `ROS2_LOG_GLOG` uses glog for Joshua
messages. ROS output flags such as disabling rosout remain honored.

ROS severity settings filter the ROS destination; glog minloglevel filters glog,
and DEBUG additionally requires glog verbosity >= 1 for that destination. FATAL
always terminates the process after logging, regardless of backend. Startup and
post-shutdown messages fall back to glog because ROS routing is unavailable.

The mode covers Joshua C++ node logs, not Python loggers or direct driver/library
LOG calls. The latter remain glog. A returned status carries no source location;
returned errors are logged at the node boundary with topic context. Drivers preserve
the failure details in their status rather than also logging the same error.
Destructor cleanup failures are logged locally when no caller can receive a status.
Standalone C++ utilities have no config input and use BOTH. The logging context
is process-wide, matching Joshua's one-node-per-process launcher; component
composition would require per-node contexts.

## Audio publishing

`AUDIO_PUBLISHER` owns ALSA microphones configured through `alsa_audio_config`.
See `config/config_preset/example/publish_audio.pbtxt`. This preset opens real
hardware; select the microphone explicitly (for example
`plughw:CARD=Webcam,DEV=0`) before launching it. Docker needs `/dev/snd` access.
The images install `libasound2-dev`; deployed packages need the ALSA runtime.

Each `std_msgs/msg/UInt8MultiArray.data` contains one serialized
`robot.perception.PerceptionPacket` with the `audio` oneof. Layout is empty.
Decode with the generated perception_packet proto. Audio is interleaved `s16le`,
and its length is `frames * channels * 2`. Sample rate, channels, frame count,
source name, sequence, and discontinuity are carried with every chunk.
`timestamp` estimates the first sample's configured RobotTime in seconds from unread
ALSA frames. It is not a hardware timestamp or a synchronization guarantee.

The source sample rate and `frames_per_chunk` determine publication cadence;
leave `publish_rate_hz` unset (zero). One source read fans out to all configured
topics. Reads are nonblocking and incomplete chunks accumulate. On capture
failure the partial chunk is discarded and the device is reopened. The first
chunk after startup/recovery sets `discontinuity`; sequence IDs increase across
recovery but reset on process restart. Consumers must reset windows on either
signal, sequence gaps, or stale input. A stalled source logs an error, never
fabricates silence. Keep subscription QoS compatible with the preset.

`capture_buffer_duration_ms` requests an ALSA buffer of 1..1000 ms; omitting it
preserves the 200 ms default. Polling uses the **negotiated** buffer and period,
since hardware may choose a different capacity. The timer aims for half a chunk
duration, batching tiny chunks at a preferred minimum of 1 ms, but never waits
longer than one negotiated period or half the buffer duration. The buffer limit
overrides that preferred minimum. This reserves headroom for delayed callbacks;
it is not a real-time scheduling guarantee.

Each callback can drain a buffer's worth of packets plus one partial packet,
then yields even if a plugin continuously supplies data. Short reads continue
until the current packet completes or ALSA has no more data. Large chunks thus
accumulate across polls, while small chunks have a budget proportional to their
required throughput. After reopening, the publisher refreshes the timer from the
newly negotiated buffer. Device failures use a one-second retry backoff; pending
chunks keep normal polling. Sustained outages are reported after two seconds,
with subsequent warnings at most once per second.

Use `//robot/perception/audio:alsa_audio_test` for a hardware-free ALSA null
plugin check. Config validation checks format bounds and duplicate device strings;
ALSA aliases for the same physical device cannot be detected statically.
`//robot/perception/audio:audio_capture_test` uses a finite fake PCM buffer and
virtual time to cover large and tiny chunks, short reads, delayed polls, changed
buffer sizes after recovery, and bounded work for always-ready sources.

## Shared control lifecycle

All ROS actuators start disabled. Enable deliberately through the torque topic
or `~/<actuator>/enable`. Each actuator also exposes `disable`, `stop`, `recover`, and
`select_<source_id>` as Trigger services under the same private path. One
`ControlGate` admits motion from the selected source. Use separate JointState
topics for multiple producers. Source selection requires disabled state.
Source IDs identify configured topics and provide no publisher authentication.

Only accepted motion renews the steady-clock lease. The watchdog checks expiry
every 10 ms, and the gate checks again at command admission. A paused or backward
RobotTime cannot extend command authority. When input-age checking is configured, reject zero, future,
expired, repeated and pre-selection or pre-recovery stamps in the receiver's
ROS clock domain. See [control policy settings](../config/AGENTS.md#control-policy).

Use `disable` to finish a normal movement. It uses the same transition as
a torque-disable command. A later enable may start another movement if
the gate is clear. Disabling preserves any pending or latched stop, fault
or expired lease. Use `stop` for a latched operator stop.

A stop, fault or lease expiry requires explicit recovery and enable. On shared
boards, `~/estop` has a separate callback group and executor thread. It
interlocks all gates without waiting for command I/O, then dispatches board stops concurrently. Each board
falls back to channel disables if its stop is unavailable or unacknowledged.
Recovery waits for all pending stops. Host recovery cannot clear firmware
latches. Recovery never replays commands. Physical stopping requires independent verification.

On orderly standalone shutdown, an enabled actuator with a live lease and no
pending stop may park at its configured idle position. A parking failure triggers
torque disable. Disabled, expired, stopped and faulted actuators take the
disable-only path, as do construction rollback, runtime failure and shared-board
shutdown. Release boards after actuator shutdown and sensor cleanup.

## Observation readiness

Each camera, lidar and position source takes one initial reading. One worker
per physical source serves all outputs at the highest configured rate. Acquisition
and native publication use independent RobotTime deadlines. A blocked read can
leave at most one read pending. Pauses and backward jumps wait for the current
deadline, forward jumps skip missed periods, and a clock failure propagates.
Shutdown wakes the worker even while RobotTime is paused.

Board scalar outputs read the coordinator cache directly. Their wall-time
publication continues during RobotTime pauses so consumers can see invalid or
stale readings. Health updates every 50 ms and receipt age uses steady time so
a stalled sensor remains observable. Native camera, lidar and position outputs
pause when unusable. Scalar packets retain the sample with `usable=false`.

Cancel all sources before joining their workers. For OpenCV, an already blocked
capture can require NodeManager's process escalation. Keep bounded backend I/O
within the supervisor's grace periods. See the [backend cancellation and recovery
contract](../robot/perception/AGENTS.md#perception-backend-contract).

## Sample identity, clocks and recording

Camera, lidar, position and board observation outputs publish `/metadata` and
`/status` as serialized `PerceptionPacket` messages in `UInt8MultiArray`, plus
a short `/health` String. Audio keeps its separate chunk stream. The metadata
companion preserves the source packet timestamp. For atomic pairing of payload
and metadata, select packet output. Scalar outputs already carry both.

Preserve the source instance, sequence, discontinuity and original receipt
times across cached reads. Scalar `sequence_id` is the device acquisition
sequence, while `sample_metadata.sequence` counts distinct samples within the
source instance. A new instance, acquisition error or device/session/subscription
change marks the next distinct sample as discontinuous.

Keep device acquisition ticks and their clock identity separate from host
receipt time. Preserve an absent Unix receipt stamp if only steady time was
recorded. A host clock ID identifies its domain without establishing cross-host
synchronization. Image, cloud and JointState headers carry the driver's RobotTime
estimate converted to the ROS epoch. Camera exposure, lidar acquisition and
servo measurement times remain unknown. Scalar packets leave the top-level
timestamp unset without a device-to-ROS mapping. See the
[packet schema](../robot/perception/proto/perception_packet.proto) for field definitions.
