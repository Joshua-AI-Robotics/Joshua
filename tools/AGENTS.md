# Developer tools

Follow the repository [AGENTS.md](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `tools/`; child directories inherit it unless they add local rules.

## Architecture contract

Tools adapt existing subsystem contracts; production runtime must not depend
on these utilities. Use protobuf configuration and factory-owned discovery
metadata rather than a parallel device registry, validation implementation,
message bus, or lifecycle manager. Recording tools consume ROS data and preserve
source metadata, validity, loss, and clock domains.

Use the nearest existing utility before introducing a wrapper. Keep model lock
regeneration reproducible and separate from runtime loading. Python bench drivers
stay here rather than in the C++ robot layer. A tool capable of device I/O or
motion follows the root hardware authorization rule.

The [MCP contract](mcp/AGENTS.md) owns read-only adapter boundaries. Test changed
tools with their existing Bazel targets in Docker; use synthetic ROS messages,
fake helpers, and temporary directories. Never substitute a physical bench run
for automated verification.

## Tools

Standalone developer utilities. Nothing here is on the runtime path — the
launcher and ROS 2 nodes never invoke these.

## Camera-head tracking replay

Run the deterministic fixture in a Docker dev shell:

```bash
bazel run //tools/decisions:head_replay
```

For a bag the default [hardware tracking preset](../config/config_preset/example/decisions_tracking_hardware.pbtxt)
declares the observations, pan steps, no-motion actions, calibration and limits.
The standalone fixture uses the simulation preset. Its
[trace](decisions/tracking_trace.json) supplies a goal, synthetic samples
and scripted replies. Its JSON Lines output records the goal revision, input
and completion feedback, action, in-memory command and subsequent feedback.

To evaluate a recorded bag with live Decisions, supply `OPENAI_API_KEY` in the
dev shell and select the preset that produced the recording. The first
subscription is the camera and the second is joint feedback. Replay checks the
first packet from each topic and the encoder unit before accepting the goal. Both topics carry
serialized `PerceptionPacket` in `std_msgs/msg/UInt8MultiArray`. Input positions
can be radians or the native unit named in the preset calibration. Supply
the recording's measured zero and scale for native encoder input.

```bash
bazel run //tools/decisions:head_replay -- --preset /path/to/tracking.pbtxt --bag /path/to/bag --goal "Keep the red mug centered." --live-decisions
```

Live playback sends selected recorded frames to the API. It paces acquisition
events by their original host receipt times on one boot clock. Bag storage
timestamps do not establish camera/encoder alignment. Both packet streams must
identify the same host clock and explicitly encode a sample sequence and steady
receipt timestamp. Zero is valid for either field. Older records with nonzero
values remain readable. An older writer that omitted a zero value must encode
it explicitly when creating a new recording. An empty clock ID or `unavailable` makes the recording
ineligible for tracking. A separate process opens and reads rosbag2 so storage
latency and cached camera records cannot block chat. It streams packets through
a bounded pipe, with joint feedback first when receipt times match.

If a provider reply arrives while due events may still be unread, the receipt
records `replay_behind` and playback suppresses the command. A sensor
discontinuity invalidates pending decisions and clears old feedback. The same
goal resumes once fresh camera and joint samples are available. Commands are
collected in memory. The [three-turn operator demo](mcp/AGENTS.md#camera-head-replay)
has a separate entry point.

## Camera-head demo presets

The operator supplies the goal through chat in both environments.

- For the XWF camera and STS3215 pan head, use
  [decisions_tracking_hardware.pbtxt](../config/config_preset/example/decisions_tracking_hardware.pbtxt).
  Give the camera node, board node and live Decisions bridge the same file.
  Camera index 0 and the board at `/dev/pan-sts` refer to devices inside the
  container. The board owns servo ID 1. The bridge resolves the actuator by
  the tracking joint name and uses its configured limits for each pan.
- For MuJoCo, use
  [decisions_tracking_simulation.pbtxt](../config/config_preset/example/decisions_tracking_simulation.pbtxt).
  It selects the tracking-head scene, offscreen camera and Decisions policy.
  Connect an MCP client over stdio to `bazel run //tools/decisions:simulation_chat`
  inside the Joshua dev environment with `OPENAI_API_KEY` and a working MuJoCo
  OpenGL backend. For headless EGL, install the container distribution’s
  `libegl1` and use `MUJOCO_GL=egl`. Ask “What can you see?”
  or “Keep the red mug near the left edge.” The simulator supplies the camera
  pixels and measured joint angle and applies admitted steps to its pan actuator.
  For centering, the simulation session estimates the main body axis of each
  distinct color in the image. It takes the midpoint of the contiguous columns
  with at least half the peak pixel count for that hue, which reduces the bias
  from a thin handle. It skips neutral colors, dominant backgrounds and hues
  with multiple qualifying bands. Using the camera field of view and the
  currently available steps, it sends the nearest centering action for each
  remaining hue with the frame. Decisions identifies the requested subject
  and chooses the action. The hints do not use simulator object poses.
  The preset offers 0.1, 0.05 and 0.025 rad pans. Near center these shift a
  stationary subject about 48, 24 and 12 pixels respectively on a 480-pixel
  image. Hold is closest within about 6 pixels of the centerline.
  For ongoing goals, [SimulationGoalSession](decisions/simulation_chat.py)
  ramps the actuator setpoint over half a sampling period (250 ms of simulated
  time, or 0.4, 0.2 and 0.1 rad/s respectively). This leaves the other half
  for inference and settling before the next image. It samples fresh frames at
  most twice per second using the same local monotonic clock as the API deadline.
  The [tracking policy](../ai/inference/AGENTS.md#asynchronous-motor-policy-sessions)
  uses the latest joint angle when the reply arrives. The simulation preset
  allows the joint to move during inference.
  A consecutive direction reversal halves the correction speed and distance.
  This can also happen when the subject changes direction. A second decision
  in the new direction restores full speed. A hold, rejection or goal change
  stops the ramp at measured feedback. A one-time step goes directly to the
  admitted target. Receipts retain the policy target in `command_rad` and
  report the ramp endpoint and signed rate in `pan_target_rad` and
  `pan_velocity_rad_s`.
  The simulation preset accepts chat routes at confidence 0.70 and frame decisions at
  confidence 0.50 with a 450 ms deadline and a 500 ms receipt-age limit.
  The STS preset requires 0.80 confidence with a 300 ms deadline. Run
  `bazel test //tools/decisions:tracking_simulation_test` in a Docker dev
  shell to exercise a scripted left decision and check that the simulated
  camera turns toward the red mug.

The live bench bridge runs separately from the Joshua launcher.

## Live camera sampling

For a chat tracking goal, the live camera bridge calls
[`LivePanTracking.sample_frame`](decisions/live_pan_tracking.py) with fresh camera
and pan feedback. The first eligible frame goes directly to Decisions. Subsequent
requests start at least 500 ms apart, with one outstanding request. The bridge
samples the latest frame after a reply, so moving the mug or bringing it into
view can trigger a new classification. The rate limit uses local monotonic time
in the same domain as policy submission and expiry.

Each request contains the operator's instruction, its initial joint position,
the current frame and measured position, and the available actions. The camera
demo also summarizes the area and mean horizontal position of each hue in a
thumbnail of that frame. Multiple objects can contribute to one hue. Decisions
uses the original image to identify the subject and the operator’s instruction
to choose the action. A change
of goal cancels pending decisions. A hold keeps the goal active. Completion
and requests for clarification release it. The model supplies visual judgment.

## Simulated pan bus

Run `bazel test //tools/decisions:pan_bus_test` in a dev shell to exercise the
Decisions adapter, ROS actuator subscriber and STS3215 driver through a fresh
pseudo-terminal. The test supplies synthetic frames and scripted step, hold and completion replies. It uses a five-second model deadline for CI scheduling.
Serial packets are checked on the simulated bus. A startup regression starts
with torque off, 1,812 measured ticks, a stored goal of zero and servo limits
of 655–3,269. The ROS enable must first hold at 1,812. A single jog commands
1,820, then the ROS stop must disable torque. The fixture also exercises a
servo that energizes on a goal write and one that rejects the hold.

[Pan command admission](decisions/pan_command.py) verifies the selected action,
request and sample identities, expiry, current encoder feedback, calibration,
joint limits and actuator limits before producing a native tick. The bench uses
local monotonic time for policy freshness and bounded waits. Direct stop cancels
the session and invokes the actuator's stop service.

## Contents

- [hardware_catalog.py](hardware_catalog.py) — shared hardware record validation,
  one device file, embedded validation history, integrity checks and bounded queries. The [catalog contract](../docs/hardware_catalog/AGENTS.md) owns its
  templates and contribution workflow; MCP is a consumer of this tool.

- [`serial/record_scalar.py`](serial/record_scalar.py) — bounded, read-only ROS
  scalar/health recording to JSONL. It retains the scalar fields and `sample_metadata`,
  including device acquisition ticks and separate host receipt clocks. It opens
  no board and sends no commands. Observation subscriptions use
  best-effort delivery to accept either publisher reliability setting; captures
  may contain gaps. See the
  [serial qualification procedure](../docs/SERIAL_COMM_QUALIFICATION.md).

- [`mcp/`](mcp/AGENTS.md) — ten read-only stdio MCP tools for config-free factory
  discovery, curated hardware models, separate historical hardware test records,
  per-call protobuf validation and device inspection, and optional private
  runtime snapshots, plus an opt-in configured camera image tool using native
  ROS subscriptions. The adapter never controls runtime or certifies hardware
  readiness; validation-only startup remains available.

- `lock_model.sh` — regenerate the per-model `requirements.lock` for one
  inference model. Model venvs install the repo-root `requirements.lock` plus
  the model's own, so this file should list **only** packages not already at
  the root.

  ```bash
  tools/lock_model.sh smolvla
  ```

  Background on the per-model dependency scheme is in
  [ai/AGENTS.md](../ai/AGENTS.md).

- `pybricks/` — host-side Pybricks/SPIKE bring-up tooling: `pybricks_driver.py`,
  its BLE transport, and a `pybricks_ble_smoke` binary that drives one motor.

  ```bash
  bazel run //tools/pybricks:pybricks_ble_smoke -- SPIKE A 90
  ```

  This talks to a real hub over Bluetooth and moves a real motor. See the
  hardware-safety section of [AGENTS.md](../AGENTS.md).

  It lives here rather than under `robot/` on purpose. The Python robot layer
  was removed; `robot/` is C++ only. **This tool is now the only way to drive a
  SPIKE hub.** The `SPIKE_HUB_BLE` board and the `MOTOR_SPIKE` motor type were
  both removed, so no preset can reach a hub through the launcher. Nothing Spike-shaped
  survives outside this directory: `ActuatorType::SPIKE_MOTOR`,
  `SpikeMotorConfig`, and `CommType::BLE` are all gone from the robot protos,
  and the tool configures itself with its own `SpikeMotorSpec` dataclass.

## Responsibilities

- One-off developer and bring-up tasks that do not belong in a build rule.
- Regenerating checked-in artifacts (lockfiles) reproducibly.

## Non-Goals

- Anything the runtime depends on.
- Environment setup and build orchestration — those are
  [scripts/](../scripts/AGENTS.md).
- Firmware flashing. Board-specific procedures belong in
  [firmware/AGENTS.md](../firmware/AGENTS.md); runtime code never flashes a board.

## Directory navigation

- [mcp/](mcp/AGENTS.md)
