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

The standalone fixture uses the simulation preset without the MuJoCo camera
geometry, so it exercises fixed steps. Its
[trace](decisions/tracking_trace.json) supplies a goal, synthetic samples
and scripted replies. Its JSON Lines output records the goal revision, input
and completion feedback, action, in-memory command and subsequent feedback.

To evaluate a recorded bag with live Decisions, supply `OPENAI_API_KEY` in the
dev shell and pass the source preset with `--preset`. A bag does not
select a default device, encoder calibration or camera geometry. The first
subscription is the camera and the second is joint feedback. Replay checks the
first packet from each topic and the encoder unit before accepting the goal. Both topics carry
serialized `PerceptionPacket` in `std_msgs/msg/UInt8MultiArray`. Input positions
can be radians or the native unit named in the preset calibration. Supply
the recording's measured zero and scale for native encoder input.

```bash
bazel run //tools/decisions:head_replay -- --preset /path/to/tracking.pbtxt --bag /path/to/bag --goal "Keep the red mug centered." --live-decisions
```

For directional presets, live playback routes a supplied `--goal` through
the Decisions chat router before streaming frames.
Scripted traces can record `"capability": "center_subject"` for centered tracking.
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
collected in memory.

## Camera-head demo presets

Use the [MuJoCo preset](../config/config_preset/example/decisions_tracking_simulation.pbtxt).
It selects the tracking-head scene, offscreen camera and Decisions policy.
Connect an MCP client over stdio to `bazel run //tools/decisions:simulation_chat`
inside the Joshua dev environment with `OPENAI_API_KEY` and a working MuJoCo
OpenGL backend. For headless EGL, install the container distribution’s
`libegl1` and use `MUJOCO_GL=egl`. Ask “What can you see?”
or “Keep any mug centered.” The simulator supplies the camera
pixels and measured joint angle and applies admitted steps to its pan actuator.
Simulation rejects presets with a robot section, even in simulation mode.

The preset uses `operator_goal.directional_tracking`. The `center_subject`
route offers six horizontal zones, `hold` and `stop`. A hold keeps the goal active.
An accepted stop ends it. Other framing goals and one-time requests retain
the configured 0.1, 0.05 and 0.025 rad steps in either direction. The preset
accepts chat routes at confidence 0.70 and frame decisions at confidence 0.50
with a 450 ms deadline and a 500 ms receipt-age limit. It samples at most
twice per second. The [tracking policy](../ai/inference/AGENTS.md#asynchronous-named-action-sessions)
checks the latest measured angle when the reply arrives.

[PanTracking](decisions/pan_tracking.py) shares frame preparation, position
feedback, goal revisions and result records between replay and simulation. Its
`open_policy` context binds the camera, joint feedback and command sink to
one [policy runtime](../ai/inference/AGENTS.md#policy-execution) for the run.
By default, `PanTracking` creates the runtime. A caller can supply an existing
runtime for the same model and preset. The tracker then uses private settings
and opens its session on that runtime.

For each goal, the tracker saves the first encoder angle whose frame and
feedback pair pass both session admission and policy validation. Later frames
keep that origin until the goal changes.

Decisions receives the camera image, operator goal and pan context without
local color hints or simulator poses. For centering it selects the horizontal
zone containing the subject's body center, excluding handles. A missing, clipped or ambiguous
subject calls for a hold. The policy projects each zone to an absolute target
using the sampled position and camera calibration. Check both the selected
zone and the resulting command in the receipt. A correct side alone does
not establish the accuracy of the distance. Recorded camera inputs can test
choice and admission but cannot show how a new command changes later images.

MuJoCo uses the scene camera when the preset omits the focal length.
Replay uses the supplied focal length in image widths when configured.
Both paths use the joint range in the policy. The MuJoCo scene allows
±0.5 rad. Replay produces proposed commands in radians and never opens a
device or publishes actuator commands.

The full admitted endpoint applies in either direction. During ongoing
tracking, `pan_target_rad` matches `command_rad` and `pan_delta_rad` records
the distance from the latest feedback at admission.

[SimulationGoalSession](decisions/simulation_chat.py) ramps the setpoint
over 250 ms for fixed steps, caps longer moves at the full-step speed
of 0.4 rad/s and records the signed rate in
`pan_velocity_rad_s`. A hold, rejection or goal change stops the ramp at
measured feedback. The simulation preset allows movement during inference.

Run `bazel test //tools/decisions:tracking_simulation_test //tools/decisions:head_replay_test`
in a Docker dev shell to check camera geometry, command admission, replay and
simulated motion. The tests use scripted answers or a mock HTTP transport.

## Contents

- [`teleop/xbox_controller/`](teleop/xbox_controller/README.md) — standalone
  Xbox input library and ROS publisher. Controller input tools live here;
  top-level `utils/` is reserved for shared Joshua software and system utilities.
  The launcher and production nodes do not depend on this package.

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
- [Xbox controller development contract](teleop/xbox_controller/AGENTS.md)
