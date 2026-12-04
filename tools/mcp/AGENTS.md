# MCP adapters

Follow the repository [AGENTS.md](../../AGENTS.md) and
[coding guidelines](../../AGENTS.md#coding-guidelines). This file owns the rules and architecture
contract for `tools/mcp/`; child directories inherit it unless they add local rules.

## Architecture contract

This directory owns bounded stdio adapters and read-only observation readers.
C++ parsing/`ValidateConfig` owns config acceptance; factory tables own software
discovery; curated model support and historical test records remain distinct.
NodeManager owns runtime processes and snapshot publication. MCP consumes those
contracts through thin adapters and never initializes drivers, commands devices,
launches/stops a robot, or turns missing/stale observations into permission to move.

Keep tool-selected paths confined to the configured root. Tool arguments cannot
choose helper executables or metadata sources. Preserve bounded input/output,
helper deadlines, cancellation/reaping, and one-helper admission behavior.
Runtime snapshots preserve source identity, receipt freshness, and provenance
limitations. Do not equate process readiness, protocol acknowledgment, historical
hardware evidence, or publication timestamps with current physical readiness.

## Verification

Use the existing SDK stdio, helper-process, path-confinement, observation, and
catalog tests in [BUILD](BUILD). Exercise malformed/oversized data, cancellation,
missing/stale sources, and independent model/test-history failures. Run the
changed `//tools/mcp:..._test` targets in both Docker test stacks. Follow the
AGENTS.md for setup smoke checks; do not launch an operator's robot to test an adapter.

## Read-only inspection MCP tools

## Local preparation and launch

Start with `./scripts/joshua_mcp.sh setup` for guided preparation and AI IDE
registration. See [MCP setup](../../docs/MCP_SETUP.md) for prerequisites, generic
client settings and recovery. The commands below remain useful for development.

Run `./scripts/joshua_mcp.sh prepare`, then `./scripts/joshua_mcp.sh check`
from the repository root. Use the absolute path to `scripts/joshua_mcp.sh` with
argument `serve` as a stdio client command. `--stack u24` selects Jazzy;
`--config-root /absolute/workspace/config` selects the actual configuration
directory to inspect. The default is this checkout's `config/config_preset`.

This CPU-only launcher retains complete artifacts and pins their image and
local Docker daemon. It needs no GPU, host ROS/Bazel, hardware mounts or robot
launch. Client connection never compiles or installs dependencies. Use `doctor`
for diagnostics; after source changes, prepare again and reconnect the client.
The manual Bazel commands below remain available for development.

`config_validation_server` exposes ten read-only tools over stdio when started
with `--inspector`. `list_supported_components()` discovers factory-owned build
metadata without a config. `list_supported_hardware(kind=None, usb_id=None, query=None)`
searches curated model support metadata. `list_hardware_test_records(hardware_id=None)`
retrieves separate historical test runs. Neither requires a candidate config.
`validate_config(config_path)`,
`list_devices(config_path)` and `describe_device(config_path, device_id)` inspect
candidate protobuf files beneath an operator-selected root. One session can
inspect several candidates. For example:

```json
{"config_path":"so100/teleoperate.pbtxt"}
```

Build in the checkout on Ubuntu 22/Humble:

```sh
docker compose -f docker-compose.yml -f docker-compose.cpu.yml run --rm -T joshua-u22 bazel build --config=u22 --config=x86-base --@rules_python//python/config_settings:python_version=3.10 //config:joshua_validate_config //config:joshua_inspect_config //tools/mcp:config_validation_server
```

Set the MCP client's command to `docker`, working directory to this checkout,
and arguments equivalent to:

```sh
compose -f docker-compose.yml -f docker-compose.cpu.yml run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false joshua-u22 /workspace/bazel-bin/tools/mcp/config_validation_server --validator /workspace/bazel-bin/config/joshua_validate_config --inspector /workspace/bazel-bin/config/joshua_inspect_config --config-root /workspace/config/config_preset
```

`--validator` is required. The executable paths cannot be overridden by a tool
call. Starting without `--inspector` and `--observation-dir` preserves the
validation-only one-tool interface.
`--config-root` is optional and defaults to the server's startup working
directory. The server opens and pins the root directory at startup, so renaming
or replacing its original pathname does not redirect subsequent calls. The
server need not find any particular config until that config is requested.
Use `joshua-u24`, `u24`, and Python `3.12` for the Jazzy stack.

`config_path` is exactly one UTF-8 string of at most 4096 bytes. It must be a
relative POSIX path with nonempty components, no `.` or `..`, and no NUL.
Requests cannot select the validator or root. The helper rejects symlinks in
any requested component, even when they point back inside the root. Missing or
inaccessible files return bounded input errors; malformed protobuf returns a
completed validation result with a bounded, one-based parser location. The
public report keeps the exact accepted relative reference.

The root tree is operator managed. Descriptor-relative nofollow lookup confines
request traversal; it is not a sandbox against hard links, mount changes,
operator-controlled directory relocation, or concurrent writes to an already
opened file. The C++ parser and `ValidateConfig` remain the authorities. The
tool does not launch Joshua, initialize ROS, open devices declared by a config,
or certify implementation support or hardware readiness. An empty config
retains the current validator's valid result.

The adapter permits one helper at a time, caps each stdout and stderr pipe at
64 KiB, and enforces a ten-second helper deadline including process creation
and file access. It kills and reaps ordinary local children on failure,
cancellation, and shutdown. If cleanup cannot finish within its two-second
budget, the service refuses further validation with `UNAVAILABLE` and an
operator restart instruction; an ordinary overlapping request receives
`RESOURCE_EXHAUSTED`. A completed invalid config is a tool result
(`isError=false`); missing input, adapter errors, timeouts, and output failures
are errors. The tests exercise the actual SDK stdio exchange in both ROS stacks.

## Catalog and device reports

`query_hardware_catalog(view="history", hardware_id="ti-lp-am243", limit=20)`
reads complete inline tests from the [device catalog](../../docs/hardware_catalog/AGENTS.md).
The default view is bounded device summaries; `view="history"` returns tests with
embedded setups, criteria, results, evidence and attribution. Optional filters are
`hardware_id`, `kind`, `query`, `result` (history only), and `validated_by` (history
only). Continue with `next_cursor` and the same filters. A large entry returns an
explicit size error; its complete device source remains available.

Each device/board has one authoritative JSON file. Add a device by adding that
file; append tests in that same file. No separate metadata or generated pages need
updating. The original two APIs below preserve their v1 camera compatibility views
by projecting from the same device files at query time.

`list_supported_hardware` reads the bundled
[device catalog](../../docs/hardware_catalog/), linked from
the [supported hardware guide](../../docs/SUPPORTED_HARDWARE.md). It requires no selected config root, factory enumeration, or runtime
observations. Call with `{}` for all models,
`{"kind":"camera","query":"XWF-1080P"}` for the
Sunplus camera, or `{"query":"SPCA2281"}` for an alias search.
`usb_id` is a case-insensitive, exact USB VID:PID match for records containing
that identifier; the Sunplus record uses model and aliases instead.
`query` is a case-insensitive substring of model, manufacturer, aliases, record
ID, driver, or identifier values. `kind` is an exact match. Filters combine
with AND. Omit unused filters; nulls and unknown arguments are rejected.
No match is an OK report with an empty `hardware` list. Model results use the
`hardware_catalog` scope and include a stable hardware ID, aliases, driver,
example preset, and intended support scope. No measurements are embedded in
model entries. Absence does not prove incompatibility with an existing driver.

`list_hardware_test_records` derives separate query results from
[device validation history](../../docs/hardware_catalog/), rendered as the
[test history guide](../../docs/TESTED_HARDWARE.md). Call with `{}` for legacy camera runs
or `{"hardware_id":"sunplus-spca2281-xwf-1080p"}` for the model's history.
`hardware_id` is an exact match. Results use the `hardware_test_history` scope,
with a `records` list containing run IDs, hardware references, dates,
Joshua commits, environments, evidence paths, measurements, and limitations.
Unknown IDs and models without tests return an empty list. Multiple runs can
reference one model; model metadata is not copied into individual runs. A new
test does not automatically add a model or change its intended support scope.
Broken model references produce `DATA_LOSS` rather than an apparent test result.

Both operations read metadata only and do not scan devices or establish current
connectivity, readiness, or compatibility of every revision. Encoded v1 reports
are bounded to 64 KiB and 128 entries. The shared device loader admits at most
256 KiB per device and 32 MiB overall. Oversized reports return
`RESOURCE_EXHAUSTED`, malformed data returns `DATA_LOSS`, and missing data returns
`UNAVAILABLE`. Default projections validate the same device sources, so malformed
history can also prevent model discovery. Requests cannot select metadata paths.
The software catalog below and existing validation/inspection report schemas
retain their meanings.

Factory implementation metadata comes from the same fixed C++ tables used to construct boards,
transports, motors and sensors. Enumeration calls no creator or driver.
`installed`, `test_only`, `demo_only` and `unimplemented` describe software
selection, with transport configuration requirements attached to each entry.
They do not certify a particular combination or physical hardware. `MOCK` is
only C++ test infrastructure. The retired TI-demo motor and standalone EtherCAT
cyclic transport are not listed; JoshuaWire EtherCAT exposes paired message and
cyclic transport with explicit endpoint and timing requirements.

Device identities are `board:<name>`, `actuator:<name>` or `sensor:<name>`.
Inventory includes at most 128 entries with identities of at most 512 UTF-8
bytes and reports the omitted count. A description searches the complete
candidate and rejects an absent or ambiguous identity. Reports include declared
configuration, topics, references and limits, with compatibility and hardware
readiness explicitly unverified. Helper output and each MCP text report are
capped at 64 KiB, including Unicode escaping; a larger report returns
`RESOURCE_EXHAUSTED`. The session remains usable for subsequent requests.

## Typed observation contract

[observation_source.py](observation_source.py) implements the standalone,
stdlib-only ABC and validated metadata records. The configured image adapter
implements this contract; the ABC itself adds no MCP tool. Existing setup and runtime-observation tools retain their schemas.

### Reader interface

`ObservationSource[T]` has exactly three abstract methods:

| Method | Adapter obligation |
|---|---|
| `describe() -> SourceDescriptor` | Return stable cached metadata, including after close, without discovery or device access. |
| `async read_latest() -> ObservationResult[T]` | Non-destructively return the latest bounded sample or explicit unavailability; repeated reads can return the same sample. |
| `async aclose() -> None` | Idempotently release reader resources and source-owned queries; concurrent calls are safe. |

Close cancels source-owned query work. Reads still pending when closure wins return
`UNAVAILABLE/CLOSED`; subsequent reads stay closed. An already completed read is
not retroactively changed. Cancellation of a caller's read task propagates after
query cleanup; closing a source must not cancel consumer-owned tasks.

**The ABC implements no lifecycle engine.** Concrete adapters enforce deadlines,
concurrency, payload validation and byte bounds, source binding, clock
comparability, freshness, and cleanup. A subclass that merely implements the
three method names has not proved those obligations. Reusable transport/codec
helpers can be composed outside the base when real adapters need them.

Bind policy at reader creation; requests cannot create unlimited helpers or
subscriptions. Configured IDs select operator-enabled readers, excluding arbitrary
model-selected ROS topics, paths or endpoints. One device can expose multiple
sources, such as image and audio.

### Metadata and results

Four frozen records describe the contract:

| Record | Fields and meaning |
|---|---|
| `ObservationLimits` | Positive finite `read_timeout_seconds` and `freshness_seconds`; positive integer `max_payload_bytes` and `max_in_flight_reads`. Defaults: 10 seconds, 3 seconds, 64 KiB and one read. |
| `SourceDescriptor` | Required `source_id`, `kind`, `schema_name`; optional `encoding`, `units`, `reference`; default limits. References configured identity without copying wiring or calibration. |
| `ObservationTime` | Integer `nanoseconds` and optional `clock_id`. Signed source time, including zero, is valid; `None` means unknown clock origin. |
| `ObservationResult[T]` | Required source ID and `Availability`; optional typed payload, receipt/source times, runtime instance, sequence, diagnostic and `UnavailableReason`. |

`FRESH` and `STALE` require a payload and a receipt time with a known clock ID;
they prohibit an unavailable reason. `UNAVAILABLE` requires no payload, a
nonempty human diagnostic and one stable reason: `NO_DATA`, `BUSY`, `TIMEOUT`,
`CLOSED`, `INVALID_DATA` or `BACKEND_ERROR`. These codes describe outcomes;
they do not promise that retry is safe. Callers never need to parse diagnostics
to identify the outcome.

Constructors enforce these metadata invariants, exact integer types (excluding
bool), and optional nonnegative sequence numbers. Text is UTF-8 without NUL,
at most 512 bytes per field; diagnostics allow 4096 bytes and can be empty for
available results. Optional text uses `None` when unknown; supplied identity,
format and clock text must be nonempty. The limits are policies for adapters to
enforce, not universal media defaults or automatic runtime bounds.

A reread preserves backend sample identity, sequence and receipt/source timestamps.
Unknown sequence or runtime identity stays `None`. Receipt freshness does not
establish acquisition freshness. Clock comparisons require a known comparable
origin, including boot/time namespace where applicable; the generic layer never
subtracts unrelated timestamps. A nonempty clock label alone verifies no
synchronization.

`Generic[T]` is a static payload contract, not runtime validation. Adapters
validate actual payload type, representation size, units and source binding.
Frozen records do not deep-freeze arbitrary payloads: supply immutable payloads
or independent owned copies. ROS adapters must preserve verified
domain/node/publisher association before reporting data; required but unverifiable
association makes a source unavailable. Such association is not physical hardware
authentication. Transport-specific provenance records remain deferred.

### Usage with a fake

Constructing metadata needs only the descriptor's three identifying fields.
An available sample additionally needs its payload and original known receipt
time. This example uses an invented clock and opens no device:

```python
from dataclasses import dataclass

from tools.mcp.observation_source import (
    Availability, ObservationResult, ObservationTime, SourceDescriptor,
)

@dataclass(frozen=True)
class Reading:
    value: float

descriptor = SourceDescriptor("sensor:example", "numeric", "example.numeric/v1")
sample = ObservationResult(
    source_id=descriptor.source_id,
    availability=Availability.FRESH,
    payload=Reading(2.5),
    receipt_time=ObservationTime(1_000_000_000, "fake-boot:fake-namespace:monotonic"),
)
```

A caller uses the same methods for either payload kind. The following uses the
[test-only cooperative fake](observation_source_test.py), not a
production adapter. The fixture supplies its known immutable sample metadata.

```python
import asyncio

from tools.mcp.observation_source import Availability, ObservationSource
from tools.mcp.observation_source_test import FakeObservationSource, NumericReading

async def inspect(source: ObservationSource[NumericReading]) -> None:
    try:
        print(source.describe())
        first = await source.read_latest()
        second = await source.read_latest()  # Can repeat the same sample identity.
        if second.availability is Availability.UNAVAILABLE:
            print(second.unavailable_reason, second.diagnostic)
        else:
            print(first.sample_sequence, second.sample_sequence, second.payload)
    finally:
        await source.aclose()

asyncio.run(inspect(FakeObservationSource(NumericReading(2.5), lambda: 1_000_000_000)))
```

[observation_source_test.py](observation_source_test.py) verifies metadata,
incomplete-ABC rejection, and SDK/ROS-free imports. Its cooperative fake covers
sample identity, freshness, errors, overlap, deadline cleanup, caller cancellation,
concurrent close, and read-after-close. Those tests establish the fake's behavior;
new adapters must independently verify their lifecycle and payload obligations.
The configured camera reader is implemented separately; audio and composed
position readers remain unimplemented.

## Optional runtime observations

`get_runtime_status()`, `get_recent_logs(cursor=None, limit=50, min_level="WARN")`
and `get_feedback(sensor_id)` read an operator-selected private snapshot
directory. Without `--observation-dir`, these tools report `UNAVAILABLE`.
The launcher and NodeManager own runtime processes; adapter `aclose()` only
closes observation descriptors. MCP never launches, stops or commands a robot.

For an operator-authorized runtime, create a directory owned by its UID with
mode `0700` on an ordinary local filesystem, then add `--observation_dir=<directory>` to the normal launcher
arguments. Optionally select one configured POSITION encoder with
`--observe_sensor=<sensor_name>`. It must use POSITION_PUBLISHER with exactly
one JOINT_STATE publisher topic and no other configured publisher on that
topic. Observation settings and the exclusive directory lease are checked
before children launch. Simulation observation is currently unsupported.
Starting a real preset requires the current hardware confirmation in
[AGENTS.md](../../AGENTS.md).

Start MCP separately with `--observation-dir <directory>` pointing at that same
directory in the same Linux boot and time namespace. Container mounts must
preserve the directory and UID. Default Compose containers run as root; create
the shared directory from that same container UID or explicitly match the
runtime and reader UIDs. A host-owned `0700` directory will not work with the
default root container. Files and directories must be private; symlinks,
special files, multiple hard links and snapshots larger than 64 KiB are rejected.
Atomic snapshots use CLOCK_BOOTTIME, a runtime instance ID and a sequence.
`--freshness-seconds` defaults to 3; old snapshots remain visible as `stale`.
Publication follows the roughly one-second process-monitoring cadence with a
bounded ROS spin budget; filesystem and DDS work have no hard realtime
guarantee.
The config provenance is the launcher's loaded config; children can reload its
path, so no identical-content claim is made.

Status reports process facts, retained exits and observation failures. ROS logs
are bounded partial `/rosout` history for configured logger names; those names
do not prove runtime provenance (`runtime_association_unverified`). Cursors
include instance and sequence, report retention gaps, reset on a new instance
and reject future sequence numbers. Invalid source timestamps/severities are
discarded; drop counts also include retention and encoded-size evictions.
Filtering advances across examined records
without skipping a later matching page.

Feedback requires the sole expected graph publisher and the actual message's
publisher GID to match. Missing, wrong, multiple or changed publishers invalidate
the cached sample. Measurements preserve source stamps and receipt age;
publication time does not establish acquisition freshness. Position is radians
relative to device zero and may measure a leader sensor. It does not establish
controlled-actuator position, tool accuracy, connectivity, readiness or task
completion. Missing observations are not permission to move.

Use protobuf presets for hardware declarations and the relevant subsystem and
[firmware](../../firmware/AGENTS.md) guides for wiring, firmware versions,
calibration and limits. New hardware requires implementation and verification;
configuration writing, motion, commissioning, and general task execution are
not capabilities of this read-only adapter.

The isolated pip locks are regenerated inside the matching Docker images with
an ephemeral venv and `pip==25.2 pip-tools==7.5.2`:

```sh
python3 -m venv /tmp/mcp-lock-env
/tmp/mcp-lock-env/bin/python -m pip install pip==25.2 pip-tools==7.5.2
/tmp/mcp-lock-env/bin/pip-compile --allow-unsafe --output-file=tools/mcp/requirements.lock tools/mcp/requirements.in
```

Use `requirements_3.12.lock` for the Python 3.12 run. Root and model lockfiles
are independent of this tool.

## Optional configured camera image

Build `//tools/mcp:image_observer` alongside the MCP/inspection targets above.
The existing ten tools remain the default; opting in adds
`get_camera_image(camera_id)`. The launcher and configured ROS node remain the
only owners of camera execution. MCP owns a passive native ROS 2 subscription,
one bounded sample and its JPEG presentation. No launcher, node, driver or
private camera manifest is added for MCP.

Start an operator-authorized camera runtime through its normal launcher, after
reading the entire preset and confirming readiness under the
[hardware rules](../../AGENTS.md#hardware-safety--read-this-first). Configure
MCP separately with these startup arguments:

```sh
--ros-config example/publish_camera.pbtxt --image-observer /workspace/bazel-bin/tools/mcp/image_observer --camera-id sensor:webcam
```

`--ros-config` is relative to the selected `--config-root`. The helper uses the
existing bounded protobuf inspection loader to resolve a
unique configured IMAGE sensor and exactly one IMAGE topic on its declared node.
This confines and parses the candidate; full configuration validation remains
the separate `validate_config` tool. The reader does not require a particular
camera driver. Cameras may share a node when each owns a distinct IMAGE topic;
overlapping configured IMAGE-topic ownership is rejected, including relative
and absolute spellings of the same topic. Requests select only the enabled
camera ID; they cannot choose arbitrary ROS topics, paths, devices or programs.
The config is reread at query boundaries. Changed endpoint mappings invalidate
cached data and restart the passive helper before a new sample can be returned.

ROS discovery must reach the already-running publisher in the same
`ROS_DOMAIN_ID`; set that environment consistently at startup. The default
CPU-only MCP launcher remains isolated, read-only and unprivileged and does not
configure a ROS network connection. To opt in through the standalone launcher,
prepare this revision, then add `--ros-config`, `--camera-id` and
`--runtime-container` to `serve`; see [camera setup](../../docs/MCP_SETUP.md#optional-camera-images).
The launcher selects the existing runtime's network/IPC namespaces and ROS
settings while keeping devices with the runtime. ROS image observation requires
this explicitly configured and tested DDS arrangement. A hardware-free Humble check
verified separate read-only, unprivileged CPU containers using `--network container:<runtime>` and `--ipc container:<runtime>`
with a shareable runtime IPC namespace. This is an explicit opt-in arrangement;
MCP never enables host networking, exposes devices or starts the runtime.

Call `get_camera_image` with `{"camera_id":"sensor:webcam"}`. A fresh result
contains one standard MCP `image/jpeg` block and bounded metadata. Stale results
contain metadata only; missing, invalid or ambiguous sources contain no image.
A compatible AI client displays or interprets the image; the tool does no
inference. The helper checks the sole expected graph endpoint and the received
message's publisher GID, then checks again on query. Publisher changes clear the
sample and refresh the subscription. These checks associate the image with a
configured ROS endpoint; they do not authenticate hardware or prove which preset
the runtime loaded. `runtime_instance` stays null and runtime/config-loaded
association remains unknown.

Limits: one camera/helper/query, a five-second read deadline and two-second
cleanup budget, 16 KiB image metadata, 64 KiB helper stderr, and RGB8/BGR8 input
up to 1920×1080 and 8 MiB with checked row stride. One sample is retained. JPEG
is aspect preserving, never upscaled, at most 640×480, quality 80 and 512 KiB.
The entire serialized MCP result is capped at 1 MiB. DDS may allocate before
application validation, so accepted-data limits are not a strict process memory
bound. Failed cleanup disables further reads until MCP restarts.

Receipt freshness uses comparable boot/time-namespace CLOCK_BOOTTIME time, with
a three-second default. Rereads preserve original receipt time, ROS header time
(`source_header_time`) and helper nonce/counter `sample_id`; ROS Image supplies
no native sequence, so `sample_sequence` is null. Acquisition freshness stays
unknown. Silence becomes stale; MCP never restarts or configures the camera.

Synthetic ROS → helper → actual MCP SDK tests decode the JPEG and exercise
source changes, publisher replacement, stale data and bounded cleanup. The
[physical C920 record](../../docs/hardware_tests/logitech_c920_mcp_2026-11-13.md)
verifies this native ROS boundary through the actual MCP SDK, including runtime
stop/restart in the same session. Physical USB unplug/replug, AI IDE rendering
and fresh-host installation remain separate acceptance checks requiring their
own evidence and applicable operator confirmation.

## Integration boundary

Before MCP exposes an operation, its implementing subsystem must define and test
inputs, outputs, state transitions, cancellation, errors, observability, and limits.
Adapters use that established interface, including ROS topics/services/actions
where appropriate, rather than adding another runtime or opening hardware drivers.
Joshua must continue to work through protobuf configuration and the normal launcher
without MCP. Capability claims must match merged implementations and their recorded
evidence; configured components do not imply a verified composed task.

## Operator requests through Decisions

An MCP client sends each whole Joshua turn to `request_decision(text, sequence)`.
The [chat router](decisions_chat_router.py) offers the session’s capabilities to Decisions, validates the choice and confidence,
reads runtime status locally or asks Responses to write a general answer, and
returns the route, outcome, reply and per-call usage. The transcript belongs
to the client. Each stdio connection starts at sequence 1, retains four recent
turns and accepts one active request. A retry of the last completed sequence
and text returns the cached result. MCP cancellation consumes that sequence.
The 20-second local monotonic deadline bounds network wait independently of
RobotTime. Current messages and bounded conversational history go to OpenAI.
Follow-ups can refer to the first 1,000 characters of a successful status reply,
including the process names shown to the operator. Raw runtime snapshots stay
with the observation reader.

Run `./scripts/joshua_mcp.sh prepare` once after checking out this revision.
Register a stdio server in the MCP client with the absolute path to
`scripts/joshua_mcp.sh` as its command and `serve-decisions` as its argument.
Give that server process `OPENAI_API_KEY` through its environment. Its
prepared Docker service can reach OpenAI and mounts the generation read-only.
Add `--observation-dir /absolute/private/snapshot-directory` to read an
operator-selected runtime snapshot. A missing or stale snapshot yields an
unavailable status. The inspection entry point is documented under
[local preparation and launch](#local-preparation-and-launch).

In a Docker dev shell, run `bazel test //tools/mcp:decisions_request_test`.

### Chat-controlled tracking in a recording

Prepare the server and configure the MCP chat client to launch
`scripts/joshua_mcp.sh serve-decisions --tracking-bag /absolute/path/to/bag`
with `OPENAI_API_KEY`. Pass `--tracking-preset /absolute/path/to/preset.pbtxt` to use the recording’s topic bindings and encoder calibration. The default is the hardware tracking preset. Use the [tracking replay packet topics](../AGENTS.md#camera-head-tracking-replay).
The server mounts the bag and any selected preset read-only. The first “Track the red mug” starts playback.
“Track the blue bottle” replaces the active goal at the current playback position.
Decisions receives the whole operator turn and the current tracking target. It can select
`stop_tracking` for a request to stop following the object or hold the camera still.
Joshua clears the goal and cancels pending frame decisions when that route meets
the 0.80 confidence threshold. Tracking continues while the intent request is in flight.
During a pending chat turn, the next sequence can interrupt it with a model-selected
stop. Cancelling that interrupt before the stop is applied records a cancelled turn.
After the stop is applied, its receipt records success even if the client cancels.
Receipts enter the session history in sequence order. Other overlapping requests
are rejected. The router offers tracking, stopping,
and tracking status for every turn with a recording configured. A tracking-status
decision reads the current playback state and the latest completed frame locally.
For a tracking or head-turn decision, a structured Responses call extracts one
named object from the operator's current message. Joshua checks that the returned
target is present as a whole span before it activates the goal or records a pan.
Each goal change invalidates pending decisions. When a bag finishes, a new
tracking request replays it from the beginning. Each playback owns one bag
reader process. Cancelling a turn that is opening a recording terminates its
reader before a retry opens another. Closing chat ends playback and reaps the reader.
Frames go to Decisions and accepted pan commands stay in memory.

### Camera-head replay

Add `--head-replay` to the `serve-decisions` arguments to offer a synthetic
camera and one in-memory pan step per explicit motion turn. This mode reads
the [replay preset](../../config/config_preset/example/decisions_head_replay.pbtxt)
through the config validator. The Decisions motor adapter receives a fixed RGB
image (blue mug on the left, red mug on the right), a target named in the
current request and a zero-radian encoder sample. The replay sink keeps the
last 64 accepted commands. It has no device endpoint or ROS command publisher.

“Look at the red mug” can record one bounded positive pan target. “Tell me
where the mug is, don't move” can send the same image to Responses for a
visual answer. Both Decisions calls require 0.80 confidence. The router offers the scene
and head-turn capabilities whenever head replay is configured. The tool result includes separate
routing, binding, visual-answer and motor timing/usage when each call occurs.

During a pending turn call `stop_decision(sequence)` to invalidate it locally.
The sink rechecks the turn, config and deadline at admission. A receipt reports
a recorded target and the replay image remains fixed across requests.

To demonstrate a camera-head session from the repository root, export
`OPENAI_API_KEY` and run:

```bash
./scripts/joshua_mcp.sh prepare
./scripts/joshua_mcp.sh demo-decisions
```

The demo opens one MCP connection to the prepared replay server and makes live
OpenAI calls. It sends three requests in order:

| Request | Expected route | Expected replay result |
| --- | --- | --- |
| Look at the red mug. | `head` | One pan target at +0.100 rad. |
| Tell me where the red mug is, don't move. | `scene` | Visual reply, no recorded command. The mug is on the right. |
| Look at the green bottle. | `head` | No recorded command. The motor choice can report a missing target or abstain on low confidence. |

The terminal shows each route, outcome, reply and recorded target. The demo
checks the route, outcome and command automatically. Read the visual reply to
check the reported location. Each run saves its requests and complete tool
reports as JSON Lines under `output/decisions-live/`. A mismatch returns a
nonzero exit code and stays in the transcript. A disconnected session leaves
the last attempted request in the file. Run the offline grading tests with
`bazel test //tools/mcp:decisions_replay_demo_test` in a Docker dev shell.
