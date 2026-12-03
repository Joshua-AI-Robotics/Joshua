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

The [tracking preset](../config/config_preset/example/decisions_tracking_replay.pbtxt)
selects the operator-target location question and sets its motion mappings,
bounds, sample skew and displacement tolerance. The tracking capability owns
the center band and ambiguity instructions. The fixture supplies its example
target. Scripted answers are bound to that target. Malformed image payloads receive an invalid-evidence receipt and playback continues. Chat or the standalone caller supplies the target for a recording. Its timing and encoder calibration
values are illustrative. The [trace](decisions/head_trace.json) contains synthetic
`PerceptionPacket` samples and scripted provider replies. Each camera delivery
triggers a decision against the latest joint sample. The JSON Lines output
identifies the frame, input and completion feedback, outcome, in-memory pan
command, and next observed feedback when available.

To evaluate a recorded bag with live Decisions, supply `OPENAI_API_KEY` in the
dev shell and select the two packet topics in a copy of the preset. The first
subscription is the camera and the second is joint feedback. Replay checks the
first packet from each topic and the encoder unit before accepting the goal. Both topics carry
serialized `PerceptionPacket` in `std_msgs/msg/UInt8MultiArray`. Input positions
can be radians or the native unit named in the preset calibration. Supply
the recording's measured zero and scale for native encoder input.

```bash
bazel run //tools/decisions:head_replay -- --preset /path/to/tracking.pbtxt --bag /path/to/bag --target "red mug" --live-decisions
```

Live playback sends selected recorded frames to the API. It paces acquisition
events by their original host receipt times on one boot clock. Bag storage
timestamps do not establish camera/encoder alignment. Both packet streams must
identify the same host clock. An empty ID or `unavailable` makes the recording
ineligible for tracking. A separate process opens and reads rosbag2 so storage
latency and cached camera records cannot block chat. It streams packets through
a bounded pipe, with joint feedback first when receipt times match.

If a provider reply arrives while due events may still be unread, the receipt
records `replay_behind` and playback suppresses the command. A sensor
discontinuity invalidates pending decisions and clears old feedback. The same
goal resumes once fresh camera and joint samples are available. Commands are
collected in memory. The [three-turn operator demo](mcp/AGENTS.md#camera-head-replay)
has a separate entry point.

### Track a named object with detector boxes

Select the [detected-object replay preset](../config/config_preset/example/decisions_detected_object_replay.pbtxt)
with the same camera and encoder topic bindings as the recording. In a Docker dev shell:

```bash
bazel run //tools/decisions:head_replay -- --preset config/config_preset/example/decisions_detected_object_replay.pbtxt --bag /path/to/bag --target "red mug" --live-decisions
```

Each replay owns one CPU YOLOX detector. Bazel supplies the pinned OpenCV Zoo
weights. The first eligible request loads them on the policy's preparation worker.
A COCO object name, optionally preceded by a color, filters the detections by
class. “Mug” and “coffee cup” select cups, and “water bottle” selects bottles.
Other descriptions consider all detected boxes. For a recognized object with
an explicit color, at least 6% of the sampled central two-thirds of the box must
fall in that color’s HSV range. This veto can reject valid targets under unusual
lighting. If several boxes still match that simple description, playback records ambiguity
and holds. A unique candidate still requires a confident identity decision.
For one to eight eligible boxes, Decisions receives the frame, target, encoder sample
and labeled crops in one request. It selects a crop, absence or uncertainty.
Joshua uses the selected box's horizontal center to map the selection to the
preset's pan choice. The middle fifth is centered. Zero eligible boxes or more than
eight suppress the command locally. Detector coverage limits which objects
the operator can track, even when they are visible in the full frame.

Frame receipts record pixel boxes as left, top, right, bottom with exclusive
right and bottom edges, the selected region when present, and the mapped choice.
Goal changes, deadlines, confidence and feedback checks apply to the full
operation including detection. The preset's two-second deadline and three-second
receipt-age limit are illustrative for recorded playback.

## Contents

- [hardware_catalog.py](hardware_catalog.py) — shared hardware record validation,
  one device file, embedded validation history, integrity checks and bounded queries. The [catalog contract](../docs/hardware_catalog/AGENTS.md) owns its
  templates and contribution workflow; MCP is a consumer of this tool.

- [`serial/record_scalar.py`](serial/record_scalar.py) — bounded, read-only ROS
  scalar/health recording to JSONL. It preserves validity and separate clock
  domains, opens no board and sends no commands. Observation subscriptions use
  best-effort delivery to accept either publisher reliability setting; captures
  may contain gaps. See the
  [serial qualification procedure](../docs/SERIAL_COMM_QUALIFICATION.md).

- [`mcp/`](mcp/AGENTS.md) — ten read-only stdio MCP tools for config-free factory
  discovery, curated hardware models, separate historical hardware test records,
  per-call protobuf validation and device inspection, and optional private
  runtime snapshots. The adapter never controls runtime or certifies hardware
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
