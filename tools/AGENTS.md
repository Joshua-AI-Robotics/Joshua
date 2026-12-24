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

## Live camera sampling

For the XWF camera and STS3215 pan head, use
[decisions_tracking_hardware.pbtxt](../config/config_preset/example/decisions_tracking_hardware.pbtxt)
for the camera node, board node and live Decisions bridge. The preset selects
camera index 0 and servo ID 1 on the board at `/dev/pan-sts` inside the container.
The bridge resolves the pan joint, converts its operational limits to radians
and supplies those bounds to chat and the policy. Replay continues to use
the policy bounds alone, even when reading samples from the physical setup.
The live preset rejects decisions after more than 0.03 rad of encoder motion.

The hardware preset's `horizontal_focal_length_widths` is the horizontal focal length in pixels divided
by the image width. The XWF estimate of 1.08 comes from three pairs of saved
640 × 480 frames and encoder angles. Recheck this estimate after changing the
lens or crop. Hardware directional tracking requires this calibration.

The hardware preset uses the bench servo's full programmed range of 655
through 3,269 ticks within the single-turn encoding of 0 through 4,095.
Match the operational limits to the installed servo before enabling it.
Encoder zero is 2,048 ticks and the idle pose is 1,999 ticks. Positions
do not wrap. MuJoCo retains the scene's ±0.5 rad
joint range. Joshua does not measure mechanical stops or cable clearance.
Before running the hardware preset, verify clearance across the entire
configured range or narrow the operational limits to fit the mount.

[LivePanTracking](decisions/live_pan_tracking.py) verifies the proposed target
and converts it to an encoder tick. At 260 ticks/s, a full 65-tick step takes
about 250 ms nominally. Measure actual travel and settling on the bench.
Run `bazel test //tools/decisions:live_pan_tracking_test` for simulated checks.

Each live demo run creates one [InferenceHost](../ai/inference/AGENTS.md#policy-execution)
with a private copy of the preset so threshold changes expire with the run.
The host subscribes to the camera and encoder and owns the policy runtime.
After discovery, `LivePanBridge` checks that the runtime's model and full
preset match the tracking configuration. It pairs frames with feedback
and checks each target. Tuning applies to the session's private settings
and final target checks. Closing the session restores the initial thresholds.
`RosPanMotor` uses the same ROS node for the configured actuator topic and
board services. Only the explicitly motion-enabled demo supplies these bindings.

Pass `None` as the node to `run_hardware` to create the host. Passing an
already bound `InferenceHost` fails before creating subscriptions or motor
clients. A caller can also supply a plain ROS node. The demo releases its
subscriptions, command publisher, service clients, parameters and callback
when the run ends and leaves the caller's node available for reuse.

The [hardware demo](decisions/hardware_demo.py) connects to already running
ROS 2 nodes. It can move the physical head. Follow the
[hardware rules](../AGENTS.md#hardware-safety--read-this-first) before starting
any of these processes. Verify the mounting, travel, cable clearance, torque
state and physical stop. Use a dedicated ROS domain and a single Docker dev
environment with the expected camera and serial device mappings. Supply
`OPENAI_API_KEY` only to the demo. The goal, selected camera images and joint
measurements go to OpenAI.

Build once in the repository root. Run each of the three binaries in a
separate terminal in the same container with the same absolute `preset` path
and ROS domain. The node IDs and names below match the hardware preset.

```bash
bazel build //ros2:board_pubsub //ros2:camera_publisher //tools/decisions:hardware_demo
preset="$PWD/config/config_preset/example/decisions_tracking_hardware.pbtxt"
bazel-bin/ros2/board_pubsub pan_test_board_pubsub 2 "$preset"
bazel-bin/ros2/camera_publisher pan_test_camera_publisher 1 "$preset"
bazel-bin/tools/decisions/hardware_demo --config "$preset" \
  --board-node /pan_test_board_pubsub --enable-motion --duration-seconds 60 \
  --goal "Follow any mug, regardless of color. Keep the center of the mug’s body aligned with the vertical centerline of the camera image."
```

The demo waits up to six seconds for fresh packets from the local Linux boot
clock and one publisher per input. The encoder publisher and sole command
subscriber must belong to the selected board node. ROS graph checks detect
conflicting endpoints and cannot authenticate devices. The
[ROS client](decisions/ros_pan.py) requires the board’s enable, disable and
stop services. Rebuild both binaries together. Normal steps use disable.
The bridge never requests recovery after a latched stop or fault.
The board owns the serial bus and the camera node owns image capture.

The duration starts after discovery and includes routing. The demo ends on
goal completion, timeout, Ctrl+C or endpoint loss. It continues spinning ROS
during shutdown for disable or stop acknowledgments. Discovery and the run limit use
local monotonic time so paused RobotTime cannot extend them. A successful
run prints the routing receipt followed by frame results as JSON Lines.
Stop the board and camera nodes separately after the run.

### Tuning a running pan demo

The tracking demo and preview subscribe to camera packets with reliable
delivery and keep only the latest sample. The camera publisher must offer
reliable delivery, as the shipped hardware preset does. The encoder keeps
its sensor data QoS. Both paths still enforce the configured receipt age.

Before the first frame the preview shows **Waiting for camera**. On a
failed request or expiry it dims the last image and marks it **Stale frame**.
The server derives the remaining lifetime from the camera's host receipt
time. The browser uses local elapsed time from the request start to expire
the display even if a response stalls. The retained image is display only.
Start and tuning require fresh frames. Stop remains available during a run,
and live display resumes automatically with a fresh frame.

For repeated operator-controlled trials, start the board and camera as above
and run the following command **instead of** the one-shot demo and separate
panel. Use a dedicated ROS domain. This command enables motion controls on
the loopback interface. Only use it on a trusted local machine.

```bash
bazel-bin/tools/decisions/hardware_demo --config "$preset" \
  --board-node /pan_test_board_pubsub --enable-motion --panel --duration-seconds 600 \
  --goal "Follow any mug. Keep the center of the mug’s body aligned with the vertical centerline of the camera image."
```

Open `http://127.0.0.1:8765/` in the host browser. Verify the preview and
travel before each Start. The duration argument sets the initial and maximum
run length in seconds. Edit the limit while idle. Each Start opens a new
demo node and policy session with preset thresholds. The elapsed display
includes discovery. The tracking time limit begins after discovery.
Stop cancels pending work and requests normal shutdown even if the preview
is unavailable. Wait for Ready before starting again. The camera remains
on between runs. Closing the tab does not stop tracking. Keep the physical
stop accessible. Inspect any fault before relaunching. Ctrl+C closes the
panel and ends the current run. Shut down the board and camera separately.

The combined panel sends the current `run_id` from `/run` as `X-Run-Id`
on reads and writes to `/thresholds`. The server returns HTTP 409 for an
inactive or mismatched run, including a slider change that finishes uploading
after a restart. The standalone panel uses the ROS parameter services
without a run ID. Each browser poll waits for its previous response or
timeout. Stop can interrupt a pending poll.

Run the browser regression test from the repository root with a simulated
camera and delayed HTTP responses.

```bash
docker build -t joshua-panel-test - <<'EOF'
FROM node:20-alpine
RUN apk add --no-cache chromium && npm install --prefix /opt/test --no-audit --no-fund puppeteer-core@24.43.1
USER node
EOF
docker run --rm --network none --shm-size=512m -v "$PWD/tools/decisions:/suite:ro" \
  -e NODE_PATH=/opt/test/node_modules joshua-panel-test node --test /suite/pan_panel_test.js
```

Each Start in `hardware_demo --panel` automatically records the configured
camera topic to a local H.264 MP4. Idle preview is never recorded. Toggle
**Camera footer** before Start to include a footer with the latest
completed decision, confidence, absolute pan change and effective limits.
Pan change compares the input and result feedback in the decision receipt.
The footer never enters the model input. Stop, timeout and normal completion
finalize the file after motion cleanup. Use **Watch** or **Download MP4**
under the preview for completed clips in this panel session. Files persist
in `output/decisions-live/recordings` by default. Select a writable host
mount with `--record-dir` when running in a temporary container.

For a second MP4 of the visible panel, use desktop Chrome. Leave **Record
this tab** checked, fit the preview and both sliders in the viewport, and
enable **Center guide** if desired. While idle, **Check recording** tests
sharing and MP4 encoding in memory without requesting motion or saving a
clip. Choose the current Joshua tab. The panel checks its capture handle
or, if the handle is absent, asks Chrome to crop the capture to this page's
root element. If verification fails, check the displayed error.
Press Start and share the current Joshua tab again to track.
Canceling or choosing another tab leaves the run idle. Browsers without
tab identity checks or MP4 recording offer camera recording alone.
The **Full panel** clip shows the visible page as it changes, including
slider movement, values, guide and timer. Browser controls, other tabs and
audio are excluded. Only camera frames go to the policy.

The recorder prefers H.264 `avc3` so a change in tab dimensions can carry
updated decoder parameters. For the older MP4 fallback, keep the window
size fixed. To verify resize handling in Chrome, use a simulated feed,
record while changing the viewport width and height, then play the saved
clip through each resize. Check every frame with
`ffmpeg -v error -xerror -err_detect explode -i "$clip" -fps_mode passthrough -enc_time_base 1:30000 -f null -`.
The frame count alone can hide decoder errors.

Use the panel's Stop button and keep the tab open until **Tab saved**.
Ending browser sharing alone ends tab recording while tracking continues.
The browser streams MP4 chunks over a loopback WebSocket authorized once
per run. This captures browser rendering that ROS topics cannot reproduce.
Only completed uploads appear as `pan-<id>-panel.mp4` alongside the camera
clip `pan-<id>.mp4`. The browser uses its own capture timing. The JSON Lines
timestamps apply only to the camera clip.

The panel reuses its validated ROS image subscription. The MP4 is a playable
review copy. Use rosbag2 for full topic replay. The encoder runs on a
worker thread with a six-frame queue. Overload drops frames instead of
blocking motor control. The panel reports recorder drops and file errors.
Frame presentation times use differences between camera host receipt stamps
on the same local boot clock. The accompanying JSON Lines file maps video
timestamps to camera identities, sequences, original timestamps, clock IDs,
discontinuities and the latest decision request. A run with no valid frames
produces no clip. The separate panel and one-shot CLI do not record.

For video and sliders, build `//tools/decisions:pan_panel` and run it in a
separate process in the same ROS domain as the camera and demo. In a
host-networked dev container, open `http://127.0.0.1:8765/` on the host.

```bash
bazel build //tools/decisions:pan_panel
bazel-bin/tools/decisions/pan_panel --config "$preset"
```

The loopback-only panel subscribes to the configured frame topic. It shows
video as soon as the camera is publishing. Its controls require a fresh frame
from a single publisher and the demo's ROS parameter services. Release a
slider or edit its number to submit a change. The displacement slider gives
more precision near zero and spans the configured travel. Restore preset
applies both original thresholds atomically. Readback shows the committed
values. The center guide is a browser overlay and never enters the policy
input. The standalone panel cannot start or stop motion. Closing the tab leaves the
demo running. Stop the panel process with Ctrl+C.

After discovery, use another terminal in the same ROS domain and container.
The hardware preset starts with `min_confidence=0.5` and
`max_displacement_rad=0.03`. For example, change one value at a time and
watch the terminal totals for each pair.

```bash
ros2 param get /decisions_pan_demo min_confidence
ros2 param get /decisions_pan_demo max_displacement_rad
ros2 param set /decisions_pan_demo min_confidence 0.3
ros2 param set /decisions_pan_demo max_displacement_rad 0.12
```

Use decimal values. Action confidence accepts 0.0 through 1.0. Displacement
accepts finite nonnegative radians and measures the absolute change in pan
position since capture. Zero requires unchanged feedback. A higher limit
allows a decision based on a frame captured farther from the current pan
angle. A lower confidence threshold admits less certain decisions. Neither
parameter changes the action size, routing confidence, deadlines, travel
limits or stop behavior.

The demo reads committed ROS parameters after each spin on the policy event
loop. Each change discards outstanding predictions and unpublished commands.
An already published target remains under the normal motion checks.
Each frame receipt includes its effective `thresholds`. A background thread
writes the choice, confidence, outcome and totals for that pair to standard
error. If the 64-line queue fills, the CLI drops progress lines so a slow
terminal cannot stall ROS feedback or Stop. The totals and final JSON Lines
receipts still include those decisions. Look for
`low_confidence`, `feedback_moved` and `expired` alongside the model's
`hold` choices. Changes last only until the demo exits.

### Pan feedback and motion

The bridge retains recent encoder samples, pairs each eligible frame with
the closest receipt in the same host clock domain, and keeps the newest
encoder reading for the final motion check. Invalid or unpaired frames do
not consume a 500 ms request slot. The hardware preset uses JPEG quality 90
at camera resolution.

One inference and one pan can be active at once. After enable the bridge
requires a new encoder receipt later than the enable acknowledgment. It
rechecks the goal, target and original deadline before publishing. An
admitted update can replace a moving target with torque still enabled.
Repeated identical moving targets do not renew the deadline. Directional
tracking skips a target already within six encoder ticks before enable,
after enable or on retarget. The receipt records `not_published` with
`motor_status` set to `at_travel_limit` for an operational endpoint or
`within_tolerance` elsewhere. A fresh update whose target was reached or
crossed while queued records `target_passed`. These updates stop an active move.
`reached` means encoder feedback after publication is within six ticks of
the motor target. Image alignment is evaluated on later camera frames.
Torque remains enabled between commands until
80% of the board lease has elapsed (1.2 seconds with the hardware preset).
The bridge sends no synthetic keepalive. A hold during motion, single-step
completion, cancellation, goal change or sensor gap releases torque.
A camera or encoder gap also invalidates pending work and cached samples.

Cancelling a pending enable requests a latched stop because the service
request may still execute. After enable succeeds, routine cancellation uses
disable. The bridge remembers invalid encoder readings and encoder callback
exceptions through motor release. A subsequent valid reading or concurrent
cancellation cannot clear the fault. These faults, stalled travel and
arrival timeouts trigger a latched stop and prevent queued targets from
being published. The arrival budget is 920 ms or nominal travel time plus 250 ms,
whichever is longer, bounded by the same 80% lease deadline. Movement
must show progress within 920 ms. The encoder's host receipt must precede
the current deadline to count as progress or arrival. A still-fresh sample
can qualify even when processed later. Motion deadlines and the 600 ms ROS
service waits use local monotonic elapsed time so they remain bounded when
RobotTime pauses. A failed stop requires operator intervention. Receipts
distinguish publication, arrival, cancellation and rejection. The command
watchdog remains active on the board node.

Each request contains the operator's instruction, its initial joint position,
the current frame and measured position, and the available actions.
A change of goal cancels pending decisions. A hold keeps the goal active.
Completion and requests for clarification release it.

## Simulated pan bus

Run `bazel test //tools/decisions:pan_bus_test` in a dev shell to exercise the
Decisions adapter, ROS board node, standalone actuator subscriber and
STS3215 driver through a fresh pseudo-terminal. The board test exercises
normal disable, re-enable and rejection after a separate board emergency stop.
The test supplies synthetic frames and scripted step, hold and completion
replies. It uses a five-second model deadline for CI scheduling.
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
