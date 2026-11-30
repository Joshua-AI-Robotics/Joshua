# MCP adapters

Follow the root [instructions](../../AGENTS.md) and
[coding guidelines](../../AGENTS.md#coding-guidelines). These directory rules
also apply to children unless they add more-specific guidance.

## Architecture contract

MCP owns bounded stdio adapters and passive readers. C++ parsing/`ValidateConfig`
owns config acceptance, factory tables own implementation discovery, and
NodeManager owns runtime processes and snapshots. Keep curated hardware support
and historical test evidence distinct from software discovery and live state.
MCP must not initialize drivers, command devices, launch/stop robots, or interpret
missing/stale observations as permission to move.

Confine requested paths to the configured root; requests cannot select helpers
or metadata sources. Preserve input/output bounds, deadlines, one-helper admission,
cancellation and reaping. Preserve source identity, clocks and provenance limits;
process presence, acknowledgments, history and publication time do not prove
physical readiness.

## Verification

Run affected [BUILD](BUILD) tests in both Docker stacks. Cover SDK stdio,
path confinement, malformed/oversized reports, cancellation, stale/missing sources,
and independent catalog/history failures. New readers must verify their own
payload and lifecycle obligations. Do not launch an operator's robot for adapter
tests; synthetic evidence does not establish hardware behavior.

## Local preparation and launch

Use `./scripts/joshua_mcp.sh setup` for preparation and client registration;
see [MCP setup](../../docs/MCP_SETUP.md) for prerequisites and recovery.
For iteration: `prepare`, `check`, then client stdio command `serve`; use `doctor`
for diagnostics. `--stack u24` selects Jazzy instead of Humble. The launcher defaults
`--config-root` to `config/config_preset`; direct server startup defaults to cwd.
After source changes, prepare again and reconnect. Connection never builds or
installs dependencies. Prepared artifacts pin the image and local Docker daemon;
default serving needs no GPU, host ROS/Bazel, devices or robot launch.

Direct startup requires `--validator`; `--inspector` enables the ten default
read-only tools. Without inspector/observations, validation-only startup remains
available. Executables and the opened config-root descriptor are pinned at startup;
renaming/replacing its pathname does not redirect queries. Build the validator,
inspector and server in Docker with the root stack/config/Python flags.

`validate_config(config_path)`, `list_devices(config_path)` and
`describe_device(config_path, device_id)` inspect multiple candidates per session.
Paths are relative POSIX UTF-8, at most 4096 bytes, with no empty, `.` or `..`
components, NUL or symlinks. Preserve the accepted reference in reports. Nofollow
lookup does not sandbox hard links, mounts, root relocation or concurrent writes.
The C++ parser/validator remain authoritative: malformed protobuf yields a bounded
one-based parser location; an empty config retains its valid result. Completed
invalid configs have `isError=false`; missing input and adapter failures are errors.

Allow one helper, 64 KiB each for stdout/stderr, and ten seconds including spawn
and file access. Failure/cancellation/shutdown kills and reaps ordinary local
children within two seconds. Failed cleanup poisons the service until restart
(`UNAVAILABLE`); overlapping requests return `RESOURCE_EXHAUSTED`.

## Catalog and device reports

Each device has one authoritative JSON file in the
[device catalog](../../docs/hardware_catalog/AGENTS.md), with tests inline.
`query_hardware_catalog` defaults to bounded summaries; `view="history"` returns
complete setups, criteria, results, evidence and attribution. Filters are
`hardware_id`, `kind`, `query`, plus history-only `result`/`validated_by`.
Continue `next_cursor` with identical filters; oversized entries fail explicitly.

Compatibility APIs project the same sources:
`list_supported_hardware(kind=None, usb_id=None, query=None)` returns model
metadata without measurements; `list_hardware_test_records(hardware_id=None)`
returns historical runs, defaulting to legacy camera runs. Model and history scopes
remain `hardware_catalog` and `hardware_test_history`. Stable hardware IDs connect
models and multiple runs; tests neither copy model metadata nor change support
claims. Unknown IDs/no matches return empty lists; broken references are `DATA_LOSS`.
See [supported hardware](../../docs/SUPPORTED_HARDWARE.md) and
[test history](../../docs/TESTED_HARDWARE.md).

`kind` and hardware ID match exactly; USB VID:PID matches exactly ignoring case.
`query` matches substrings ignoring case across model, manufacturer, aliases, ID,
driver and identifiers. Filters combine with AND; omit unused fields, reject nulls
and unknown arguments. No selected config, device scan or runtime is required.
Missing metadata is `UNAVAILABLE`, malformed data `DATA_LOSS`, oversized reports
`RESOURCE_EXHAUSTED`. Limits: 64 KiB/128 entries per v1 report, 256 KiB per device,
32 MiB total. Shared-source validation means malformed history can block model
queries. Absence does not prove incompatibility; metadata proves no live readiness.

`list_supported_components()` enumerates fixed factory tables without calling
creators/drivers. `installed`, `test_only`, `demo_only`, `unimplemented`, and
transport requirements describe software selection, not qualified combinations.
`MOCK` is test-only; retired TI-demo/standalone EtherCAT entries stay absent.
JoshuaWire EtherCAT exposes paired message/cyclic transport with endpoint/timing
requirements.

Device IDs are `board:<name>`, `actuator:<name>`, `sensor:<name>` (512 UTF-8 bytes
maximum). Inventory returns at most 128 entries plus omitted count; descriptions
search the complete candidate and reject missing/ambiguous IDs. Reports retain
config, topics, references and limits without asserting compatibility/readiness.
Helper output and MCP text are capped at 64 KiB including Unicode escaping;
oversize errors leave the session usable. Existing report schemas retain meaning.

## Typed observation contract

[observation_source.py](observation_source.py) defines a stdlib-only ABC and frozen
metadata records; it adds no MCP tool or lifecycle engine. Camera implements this
contract; audio and composed position readers remain unimplemented.

### Reader interface

`ObservationSource[T]` requires `describe() -> SourceDescriptor` (cached, valid
after close, no discovery/device access), `async read_latest() -> ObservationResult[T]`
(non-destructive, bounded latest sample or explicit unavailability), and
`async aclose() -> None` (idempotent, concurrent-safe reader/query cleanup).

If close wins, pending/subsequent reads return `UNAVAILABLE/CLOSED`; completed
reads remain unchanged. Caller cancellation propagates after query cleanup;
source closure must not cancel consumer-owned tasks. Adapters enforce deadlines,
concurrency, validation, byte bounds, binding, clocks and freshness themselves.
Bind policy at creation: configured IDs select enabled readers, not arbitrary
model-selected topics/paths/endpoints or unlimited subscriptions/helpers.
A device may expose multiple sources; share helpers outside the ABC only when needed.

### Metadata and results

| Record | Contract |
|---|---|
| `ObservationLimits` | Positive finite timeout/freshness, positive integer bytes/in-flight reads; defaults 10 s, 3 s, 64 KiB, one read. Adapters enforce these policies. |
| `SourceDescriptor` | Required source ID, kind, schema; optional encoding, units, reference; default limits. Reference configured identity without duplicating wiring/calibration. |
| `ObservationTime` | Integer nanoseconds, optional clock ID; signed/zero source times are valid, unknown origin is `None`. |
| `ObservationResult[T]` | Source ID, availability; optional payload, receipt/source times, runtime instance, sequence, diagnostic and unavailable reason. |

`FRESH`/`STALE` require payload and receipt time with known clock ID, without an
unavailable reason. `UNAVAILABLE` requires no payload, a nonempty diagnostic and
one reason: `NO_DATA`, `BUSY`, `TIMEOUT`, `CLOSED`, `INVALID_DATA`, `BACKEND_ERROR`.
Reasons need no diagnostic parsing and do not imply retry safety.

Constructors reject bool-as-integer, negative sequences, NUL and invalid UTF-8.
Text is bounded to 512 bytes, diagnostics to 4096; available diagnostics may be
empty. Optional unknown text is `None`; supplied identity/format/clock text is
nonempty. Rereads preserve sample identity, sequence and receipt/source times;
unknown sequence/runtime identity remains `None`.

Receipt freshness is not acquisition freshness. Compare clocks only with verified
common origins, including boot/time namespace; labels alone prove no synchronization.
`Generic[T]` is static typing, not payload validation. Adapters validate type,
size, units and binding, and provide immutable payloads or independent copies.
Required but unverifiable ROS domain/node/publisher association makes configured
sources unavailable; association does not authenticate hardware.

### Usage with a fake

Use [observation_source_test.py](observation_source_test.py) for examples and the
cooperative fake. Tests cover metadata/ABC validation, SDK/ROS-free imports,
identity, freshness, errors, overlap, deadlines, cancellation, concurrent close
and read-after-close. They establish the fake's behavior, not a new adapter's
lifecycle or payload correctness.

## Optional runtime observations

`get_runtime_status()`, `get_recent_logs(cursor=None, limit=50, min_level="WARN")`
and `get_feedback(sensor_id)` consume a private snapshot directory. Without
`--observation-dir`, return `UNAVAILABLE`; closing MCP only closes reader resources.
For an authorized runtime, use a UID-owned `0700` local directory and launcher
`--observation_dir=<directory>`. Optional `--observe_sensor=<name>` selects one
POSITION_PUBLISHER with exactly one JOINT_STATE topic and no competing configured
publisher. Validate settings and exclusive directory lease before launching children.
Simulation observation is unsupported; real presets require root hardware approval.

MCP must see the same directory, UID, Linux boot and time namespace. Match container
UIDs explicitly; default root runtime containers cannot use a host-owned private
directory. Reject non-private paths, symlinks, special files, multiple hard links
and snapshots over 64 KiB. Atomic snapshots carry CLOCK_BOOTTIME, runtime instance
and sequence. Freshness defaults to three seconds; older snapshots remain `stale`.
Publication follows roughly one-second process monitoring with bounded ROS spin,
without hard-realtime filesystem/DDS guarantees. Config provenance identifies the
launcher's loaded config; children may reload its path with different contents.

Status includes process facts, retained exits and observation failures. Logs are
bounded partial `/rosout` history for configured logger names, with
`runtime_association_unverified`. Instance/sequence cursors report gaps, reset on
restart and reject future sequences. Discard invalid source stamps/severities;
count retention/size evictions, and advance filtering without skipping matching pages.

Feedback requires the sole expected graph publisher and received-message GID to
match; missing/wrong/multiple/changed publishers invalidate cached data. Preserve
source stamps and receipt age. Position is radians relative to device zero and
may measure a leader; it proves neither acquisition freshness, controlled-actuator
position, accuracy, connectivity, readiness nor completion. Hardware declarations
remain in protobuf; use subsystem/[firmware](../../firmware/AGENTS.md) guidance for
wiring/calibration. MCP adds no commissioning, config writing or motion capability.

Regenerate isolated MCP locks inside the matching Docker image using an ephemeral
venv with `pip==25.2`, `pip-tools==7.5.2` and `pip-compile --allow-unsafe` on
`tools/mcp/requirements.in`. Output `requirements.lock` for Python 3.10 or
`requirements_3.12.lock` for 3.12; root/model locks remain independent.

## Optional configured camera image

Build `//tools/mcp:image_observer`; opt-in adds `get_camera_image(camera_id)` to
the ten defaults. The configured runtime owns acquisition; MCP owns a passive
subscription, one sample and JPEG formatting. Use startup `--ros-config <relative-preset>`,
`--image-observer <helper>` and `--camera-id sensor:<name>`. Standalone `serve` also
requires `--runtime-container`; see [camera setup](../../docs/MCP_SETUP.md#optional-camera-images).
The runtime must already be authorized/running with matching DDS domain, its own
non-host network namespace and shareable IPC. MCP joins its namespaces without
host networking, device mounts, driver changes or runtime startup.

The bounded protobuf loader resolves one configured IMAGE sensor and one IMAGE
topic on its declared node; full validation remains `validate_config`. Shared
nodes are allowed with distinct topics; normalized overlapping ownership is rejected.
Requests select only the enabled camera ID. Reread config at query boundaries;
changed mappings clear data and restart the passive helper. Require the sole
expected graph endpoint and message publisher GID, recheck on query, and clear
samples/refresh subscriptions on publisher changes. This associates a configured
ROS endpoint, not authenticated hardware or a verified loaded preset:
`runtime_instance` stays null and runtime/config association unknown.

Fresh reads return standard MCP `image/jpeg` plus metadata; stale reads return
metadata only, unavailable/invalid/ambiguous sources no image. Clients display or
interpret images; the tool performs no inference. Limits: one camera/helper/query,
five-second read, two-second cleanup, 16 KiB metadata, 64 KiB stderr, RGB8/BGR8 up
to 1920×1080/8 MiB with checked stride. JPEG preserves aspect, never upscales, and
is at most 640×480, quality 80, 512 KiB; serialized MCP result at most 1 MiB.
DDS allocation can precede validation. Failed cleanup blocks reads until restart.

Receipt freshness uses comparable boot/time-namespace CLOCK_BOOTTIME (three seconds
default). Rereads preserve receipt/header time and helper nonce/counter `sample_id`;
`sample_sequence` is null, acquisition freshness unknown. Silence becomes stale;
MCP does not restart/reconfigure the camera. Synthetic SDK tests cover JPEG,
source/publisher changes, staleness and cleanup. The [C920 record](../../docs/hardware_tests/logitech_c920_mcp_2026-11-13.md)
covers native ROS/SDK and runtime restart; USB unplug/replug, client rendering and
fresh-host installation require separate evidence/authorization.

## Live ROS topic inspection

After preparation, `serve --ros-inspection --runtime-container <running-container>`
adds `list_ros_topics()`, `get_ros_topic_info(topic)` and
`read_ros_topic_once(topic, timeout_seconds=3)`. It uses the camera path's pinned
container/domain/localhost settings and namespace requirements, without camera or
preset selection; both interfaces may coexist. Offline/validation-only defaults
remain unchanged. Direct startup pins `--ros-inspector <helper>`; tool calls cannot
choose helper, domain, config root or container.

`RosInspector` reuses `ValidationService` admission, ten-second deadline, 64 KiB
pipes and two-second kill/drain/reap budget; failed cleanup blocks calls until
restart. Only the child initializes native rclpy discovery/subscriptions and loads
installed message types. No shell `ros2`, drivers, commands or runtime lifecycle.
Listing observes one second and at most 256 topics; info admits 128 total endpoints
with types, node/namespace, GID and QoS. Snapshots are bounded/non-atomic, not complete;
unresolved endpoint names/namespaces are null. Require absolute native topic names
of at most 256 characters, without substitutions or caller-selected Python imports.

Reads allow 0.1–5 seconds for discovery/reception after ROS initialization, using
depth-one, best-effort, volatile QoS; no retained history. Reject multiple types;
uninstalled types return `UNIMPLEMENTED`. Generated fields become nested JSON,
bytes base64, numeric arrays values, nonfinite floats explicit objects. Limits:
60 KiB serialized message/helper report, 8192 values, 16 levels; oversize returns
`RESOURCE_EXHAUSTED` without successful truncation. DDS/deserialization allocations
can precede checks, so these are not strict process memory bounds.

This unbound graph-debugging interface is not a configured `ObservationSource` or
trusted feedback path. Exact sample publisher association, source timestamp,
acquisition freshness, loaded configuration and hardware readiness remain unknown.
Preserve endpoint GIDs as graph facts and headers as message fields; do not infer
sample provenance. Receipt time is helper-local monotonic for elapsed-time bounds,
not RobotTime or cross-process time. Camera source checks/JPEG remain unchanged.
`ros_inspection_test` covers arguments/helper failures/cancellation;
`ros_topic_inspector_test` covers native discovery, types, limits, short deadlines
and SDK calls with synthetic publishers on both stacks.

## Integration boundary

Expose an operation only after its owning subsystem defines/tests inputs, outputs,
state transitions, cancellation, errors, observability and limits. Adapt established
ROS topics/services/actions rather than adding a runtime or opening drivers.
Joshua must work through protobuf and its normal launcher without MCP. Match
capability claims to implemented behavior and evidence; configured components do
not establish a verified composed task.
