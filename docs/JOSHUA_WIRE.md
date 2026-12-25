# JoshuaWire protocol contract

JoshuaWire **0.2.0 / wire revision 4** is the shared, transport-independent
contract for MCU boards with mixed actuators, sensors and I/O. This document is
normative for the shared codec and the remaining stacked implementations.
Revision 4 supersedes the in-development revisions 2/3; it retains their frame
shape and 96-byte bound but changes discovery and all response payloads. The
separate JW1 codec and existing hardware consumers retain their current bytes.
No firmware is flashed or runtime board migrated by this change.

## Responsibility boundaries

| Owner | Required responsibilities |
| --- | --- |
| Core codec/session/endpoint (this PR) | Bounded complete frames, CRC, correlation, one MCU session, exact duplicate replay, core command scope, common reply/error schemas, discovery and state schemas. No device I/O. |
| Versioned profiles (this PR's initial codecs) | Operation IDs, payload/metadata types, units, acquisition validity/freshness, configuration schema and semantic validation. Extensible independently of framing/session. |
| Shared host coordinator (stacked PR H below) | One queue, ID allocator and in-flight slot for every driver and transport of one MCU; priority, deadlines, retry policy, compatibility checks and reconciliation. Drivers submit semantic profile operations. |
| Board firmware/backends (stacked PR F) | Stable function/device catalog, bounded dispatch, background acquisition, resource arbitration and staged hardware configuration, safety implementation and authoritative queryable state. |
| Transport adapters (stacked PR T) | Bounded framing/reassembly, transport availability/cancellation/deadlines, flushing retained data, MCU identity binding, cross-plane publication order and watchdog service. They do not allocate independent session/message IDs. |
| Host protobuf config | Intended wiring, settings, enabled functions, and policy. Discovery describes what exists/can operate; it never replaces desired configuration. |

A new device profile adds a separate payload codec and host/backend dispatch
registration. The core treats profile IDs and operation data as opaque; adding
it requires no board enum, framing change, or session algorithm change.
`jw_drive_t` remains actuator-only metadata. A transport may carry existing
profiles on a new board without adding its vendor/product to a core enum.

## Envelope and limits

All multibyte integers are little-endian; floats are IEEE-754 binary32.
Semantic C structs are not packed wire representations.

```text
[sync:a5][length:u8][revision:4][session:u32][message:u32]
[command:u8][function:u8][payload...][crc16:u16]
```

Length and CRC cover revision through payload. CRC is CCITT-FALSE. Session and
message IDs are nonzero. Frames are 15..96 bytes; payloads are at most 81 bytes.
The function byte is a stable ID `0..254`; `255` selects board scope. This is an
explicit limit of 255 functions, not an eight-entry board array. Larger ID spaces
require a future envelope revision. The core implements no allocation,
fragmentation, or bulk transfer; the optional sensor-stream extension below
preserves this frame bound. Oversized/partial/bad-CRC/wrong-
revision frames are discarded before dispatch and do not consume an ID. A
transport must reject or boundedly reassemble data before passing one complete
frame; unbounded buffers and automatic version downgrade are prohibited.

Every response echoes session, message, command and function. Opt-in sensor
notifications use the separate namespace described under sensor streaming below
and are never responses. A host rejects them as commands; the firmware session
discards inbound notifications without changing request IDs or replay state.
Each response payload starts
with `[status:u8][execution:u8]`, followed by command/profile-specific data.
The common prefix leaves at most 79 bytes of response data; a PROFILE request's
five-byte selector leaves at most 76 bytes of device payload. A response is never
identified by inspecting a sensor value's first byte.

| Execution | Meaning |
| --- | --- |
| REJECTED (0) | Operation did not execute and was not queued. |
| ACCEPTED (1) | Bounded asynchronous action accepted; query its token before assuming completion. |
| COMPLETE (2) | Firmware action finished; says nothing by itself about physical motion or safety. |
| UNKNOWN (3) | Execution may have occurred; reconciliation required. |

`OK` (1) requires ACCEPTED or COMPLETE. `ERROR` (2) requires COMPLETE and means a
confirmed operation failure, potentially with partial physical effects; query
state before deciding recovery. `OUTCOME_UNKNOWN` (12) requires UNKNOWN and no
extra data. All remaining statuses require REJECTED:

| Status | Meaning / retry policy |
| --- | --- |
| UNSUPPORTED (3) | Operation/core command not implemented or not advertised. Fix the request. |
| INVALID_CHANNEL (4) | Function does not exist, or command has the wrong board/function scope. |
| INVALID_PAYLOAD (5) | Malformed request or invalid values. No partial configuration/action. |
| UNAVAILABLE (6) | Device cannot operate, including safety dependencies. GET_STATUS gives the reason/recovery. |
| NOT_READY (7) | No usable acquisition is available yet; service conversion outside dispatch and issue a new read later. |
| BUSY (8) | Queue/resource capacity or active-configuration guard rejected admission. A later new-ID request is permitted. |
| RESOURCE_CONFLICT (9) | Configuration rejected; detail is `[owner:u8][kind:u8][resource:u16]`. Existing configuration is preserved. |
| PROFILE_MISMATCH (10) | Wrong profile ID/major or unsupported minor version. |
| STALE_DISCOVERY (11) | Generation changed; restart enumeration before enabling anything. |

Unrecognized status/execution values or invalid combinations are malformed
responses and cannot prove success/failure. Handler API failures/malformed replies
are converted to a cached OUTCOME_UNKNOWN, because the endpoint cannot know
whether the handler produced a side effect before failing.

## Core commands and discovery

Core operations are mandatory in revision 4. Board-only commands use function
255; PROFILE and DESCRIBE_FUNCTION require a real function ID. GET_STATUS accepts
either. Unsupported optional safety scope returns UNSUPPORTED. Retired global
device opcodes `02..06,09..0a` return UNSUPPORTED; device operations use PROFILE.
Lengths below exclude the common response prefix.

| ID / command | Request | Successful response data |
| --- | --- | --- |
| 01 IDENTIFY | empty | 52-byte board/limit description below |
| 07 ESTOP | safety domain:u16 (`0` = entire board) | empty, ACCEPTED or COMPLETE; query status |
| 08 RESET_SESSION | empty, new nonzero session | empty, COMPLETE; outputs disabled/configuration invalidated, no physical verification implied |
| 0b PROFILE | profile:u16, major:u8, minor:u8, operation:u8, profile payload | profile response; empty allowed for mutations |
| 0c DISCOVER | generation:u32, cursor:u16 | generation:u32, total:u16, next:u16, count:u8, up to four 13-byte descriptors |
| 0d DESCRIBE_FUNCTION | empty | 13-byte descriptor followed by metadata defined by its profile version |
| 0e GET_STATUS | empty | 19-byte board/function state below |
| 0f GET_DEPENDENCIES | generation:u32, cursor:u16 | generation:u32, next:u16, count:u8, up to sixteen dependency records |
| 10 RECOVER | safety domain:u16 | empty, ACCEPTED or COMPLETE; never enables actuators |
| 12 CONFIGURE_WATCHDOGS (opt-in) | communication_us:u32, target_us:u32 | exact eight-byte policy echo, COMPLETE; disabled-only |

IDENTIFY data, in order:

```text
vendor:u32, product:u32, firmware_name:16 bytes,
boot_id:u32, discovery_generation:u32, function_count:u16,
max_frame:u16, max_inflight:u8, max_page_entries:u8,
max_handler_us:u32, safety_flags:u32,
protocol_min:u8, protocol_max:u8, supported_planes:u32
```

Vendor/product are informational. Revision 4 requires frame limit 96,
max_inflight 1, page limit 1..4, nonzero dispatch bound, boot ID and generation.
Supported planes are MESSAGE (bit 0, mandatory) and CYCLIC (bit 1, optional).
Unknown safety/plane bits are preserved. Enabling a required function requires
host support for its safety semantics, protocol revision, transport plane,
profile ID/major/minor and operations. The host must check advertised protocol
range contains the actual frame revision. EtherCAT also gates layout/slot sizes
using its compatibility descriptor before publishing frames. A serial probe
uses an explicit configured revision and bounded RESET/IDENTIFY exchanges;
failure reports incompatibility/unreachability, never a silent fallback.

Function descriptor:

```text
function:u8, device:u16, profile:u16, major:u8, minor:u8,
operations:u32, safety_domain:u16
```

Function IDs are unique, stable across reset/reboot and independent of
configuration order. Device IDs group functions of one physical device. A smart
actuator can expose four function IDs for motor control, encoder, temperature,
and diagnostics with the same device ID and independent profiles/operation
bitmaps. Profile ID/major zero are invalid; unknown nonzero IDs, operation bits,
and device IDs survive discovery even if the host cannot use them. Bit N
advertises operation N (0..31). New major versions may break a schema; minor
versions must retain old request/response layouts for explicitly requested older
minors. A host requests only a version it knows, not the advertised newest minor.

First DISCOVER uses generation=0,cursor=0. The returned generation is required on
subsequent pages; the cursor is an enumeration index, never a function ID.
`next=ffff` terminates. Zero functions returns an empty terminal page. Subsequent
cursors advance strictly by count; enumeration is sorted by function ID and
stable within a generation. The host rejects repeated IDs/cursors, mismatched
totals, incomplete catalogs and changing generations, including changes between
DISCOVER and DESCRIBE_FUNCTION (bracket metadata queries with IDENTIFY). Both
catalog and dependencies use the same generation. GET_DEPENDENCIES starts at
cursor=0 with the identified generation. Dependency records are
`[cause_domain:u16][affected_function:u8][effects:u8]`; multiple domains may affect
one function. Effects are output disable, power loss, execution interruption and
communication interruption (bits 0..3). Domain 0 covers the entire board; named
domains enumerate every directly/transitively affected function. A board-wide
communication interruption must be advertised in safety_flags as well.

The dependency index supports at most 65,535 records; a board must reject a
catalog/configuration that exceeds that bound rather than truncate dependencies.
Hosts bound enumeration to the cursor space (at most 4,096 dependency pages) and
reject repeated or non-advancing cursors. max_page_entries refers to DISCOVER;
GET_DEPENDENCIES has the fixed sixteen-record bound in this revision.

Discovery pages are at most 61 bytes and dependency pages 71 bytes before the
reply prefix, so board size never grows a response beyond the frame bound.
Metadata that cannot fit must use a separately versioned, bounded profile
operation; this revision does not imply a generic bulk-transfer service.

### Opt-in configurable software watchdogs

`JW_SAFETY_CONFIGURABLE_WATCHDOGS` (IDENTIFY safety bit 4) advertises core command
0x12. It is board-scoped, negotiated, and optional in revision 4. The request and
successful reply data are exactly eight little-endian bytes: communication timeout
then target-freshness timeout, both in microseconds. Each must be 10000..10000000;
zero or out-of-range values are rejected without changing the prior policy.
Configuration requires every actuator disabled and no ESTOP/fault latch. It never
enables outputs. The ordinary session owns IDs, replay, uncertainty and the common
reply; a duplicate policy request does not restart a watchdog deadline.

The mixed reference image requires this policy before actuator enable or sensor
subscribe. Only newly dispatched successful commands refresh communication; exact
cached retries do not. Only fresh accepted target/enable commands refresh the
per-channel target deadline. Queries cannot refresh a moving target. A completed
position goal or zero velocity has no moving-target deadline, while enabled
holding outputs still require communication. Sensor-only streaming also requires
communication. Evaluation runs before motor servicing and independently of RX,
TX and conversion progress. Expiry disables/unconfigures outputs, cancels streams
and conversions, latches DEVICE_FAULT with ACTION_COMPLETE and unsupported physical
verification. It is a software-loop bound, not an independent hardware watchdog.
Reset preserves the latch and clears policy; recovery never restores targets,
subscriptions, configuration or enable state. Explicit recovery, policy/configure
and enable are required again. The existing independent 20 ms serial TX-fault
mechanism remains in force. Physical timeout/stop claims require qualification.


## One session owner per MCU, across all functions and transports

Firmware has exactly one `jw_endpoint_t`/`jw_firmware_session_t` per MCU. Serial,
mailbox and cyclic adapters enqueue into the same serialized dispatch loop.
The host resolves all motor/sensor/I/O handles and transport planes of that MCU
to **one coordinator**, including reconnect and teardown. Independently locked
per-driver or per-transport sessions are invalid. Two host owners cannot operate
the same MCU concurrently; an intentional takeover resets/disables the board.
Session IDs are correlation, not authentication or protection against resets.

The coordinator allocates monotonically increasing message IDs **when dispatching**,
not when producers enqueue work. It holds one in-flight slot across every plane
until a correlated reply or a deliberate resolution of an uncertain outcome.
It never holds transport/master locks while waiting. Before wrap, stop admission,
disable outputs, reset with a fresh session, and reconcile/configure explicitly.
Firmware admits IDs greater than its previous ID; gaps are legal. Lower IDs and
changed requests reusing an ID are discarded. An exact duplicate of the most
recent request replays the identical cached response without calling handlers,
including ACCEPTED, errors, and OUTCOME_UNKNOWN. No earlier replay cache exists.

A timeout/cancellation after publication is a **host-local unknown outcome**,
not a confirmed firmware rejection. Before sending another ordinary request,
retry the exact same complete bytes/ID within a bounded retry budget. Retrying
with a new ID can execute twice and is prohibited for uncertain mutations. A
NOT_READY/BUSY reply is known rejection: later attempts get new IDs, otherwise
exact retries would replay the same rejection forever. Accepted asynchronous
work must not be resubmitted: query status/data using subsequent IDs and the
original action token. Backends retain observable completion until the next
state-changing operation on that function; the coordinator gates such mutations
until completion is reconciled. Background sensor acquisition is not repeated
by request replay and is canceled/invalidated on reset as appropriate.

When retry budget expires, retire the unresolved request, mark affected state
unknown and gate further mutations; send only state queries, a bounded stop, or
reset/recovery. Queries can show actual resulting state but cannot necessarily
prove whether a non-idempotent historical action executed. Never automatically
resubmit such an action across a new session/reboot. Operation-specific durable
transaction IDs, if needed, belong to a future profile; volatile replay does not
provide exactly-once execution across reboot.

A pending slow request cannot monopolize ESTOP: the shared coordinator can retire
its ID and send a higher-ID stop through a reserved safety slot. This is still
one published request at a time. The old response/action outcome is then unknown;
never retry its retired ID. The host queries all affected states afterward.
Safety cannot preempt an already executing synchronous callback, hence the hard
handler bound. Out-of-band watchdog/safety behavior belongs to board firmware.

Reconnect blocks all users of every plane, cancels/invalidates retained slots,
flushes streams, and RESETs once with a fresh session. Reset disables outputs,
invalidates configuration and pending work, and **does not clear an ESTOP latch**.
IDENTIFY, complete discovery/dependency/metadata validation and board/all affected
function status queries reconcile actual state before desired protobuf settings
are reapplied. Actuator re-enable requires an explicit authorized enable action.
A reboot changes boot_id and clears session/replay; stale samples/clock mappings
are invalid. Old normal frames cannot execute in the new session. Delayed resets
from another session can still disable the board; adapters must retire old reset
attempts as well, and the host must treat a resulting lost session as unreachable.

## Bounded acquisition, scheduling and configuration

Every handler and reset callback must return within IDENTIFY.max_handler_us, the
board's tested worst-case dispatch budget. The endpoint invokes synchronous
callbacks; it cannot enforce or preempt that budget. A backend must not advertise
a bound it cannot honor. Hosts reject a dispatch bound that exceeds their configured control/stop budget.
No conversion, serial-bus timeout, blocking allocation,
or unbounded loop runs in dispatch. Reads return cached samples or NOT_READY;
conversion/bus work uses a cooperative state machine or bounded background worker
that cannot starve dispatch/control/watchdogs. A queued configuration/stop returns
ACCEPTED with the session/message action token, followed by queryable completion.
Partial apply failures return ERROR and observable fault/recovery state. Queue
capacity rejection returns BUSY before any side effect.

Host and firmware queues are bounded with safety capacity reserved independently
of sensor work. Priority is stop/watchdog, deadline-bound control, configuration,
then sensor polling. A declared polling quota prevents starvation when control
has slack; sensor work cannot extend a control deadline. Coalesce unissued reads
or targets only when profile semantics explicitly permit it; never coalesce a
published/uncertain mutation or relative/non-idempotent action. Producers see
admission failure instead of unbounded latency. Sensor deadlines include
conversion separately from the request's dispatch/transport deadline. EtherCAT
mailbox budgets remain below cyclic slack as defined in the companion plan.

The firmware owns one board-wide resource registry for pins, timer groups, ADC
channels/units, buses, DMA/interrupt resources and power dependencies. A profile
configuration specifies intended settings from the host protobuf; the backend
translates them into claims and validates the **whole proposal** before applying
anything. Claims are keyed by kind/resource ID and function owner. Sharing is
allowed only if every claimant opts in and compatibility settings agree (e.g.
PWM timer frequency, ADC mode or bus timing). Resource kinds/settings can be
extended by a backend without changing core framing. A sensor cannot claim an
active STEP pin, and a timer change cannot disrupt another PWM function.

Configuration is serialized board-wide and allowed only in a permitted disabled
state. Ownership changes are staged with hardware changes, committed together,
and rollback restores the previous configuration on rejection/apply failure.
If rollback cannot be guaranteed, latch all potentially affected outputs
disabled and expose ERROR/fault/reconfiguration status; never claim unchanged
hardware. Explicit disabled release or session reset releases claims; ESTOP can
retain claims until recovery. The `jw_resource_replace` helper provides bounded,
all-or-nothing registry preflight/commit; it does **not** provide GPIO rollback
or check enabled state. Backends must stage hardware before committing the
registry, or snapshot/rollback under the same lock. No callback may reconfigure
another owner's resource implicitly. Runtime discovery never invents wiring.

## Safety state and recovery

IDENTIFY.safety_flags advertises board ESTOP, named-domain ESTOP, physical
verification support and communication interruption (bits 0..3). The dependency
catalog declares what an ESTOP can affect. GET_STATUS is authoritative after lost
notifications/reconnect; events are not required. Its data is:

```text
state:u8, reason:u8, recovery:u8, stop_phase:u8, verification:u8,
epoch:u32, action_session:u32, action_message:u32,
action_execution:u8, action_status:u8
```

State is UNKNOWN, DISABLED, READY, ACTIVE, UNAVAILABLE or FAULT (0..5). Reasons
are NONE, SESSION_RESET, ESTOP, SHUTDOWN_DEPENDENCY, DEVICE_FAULT or REBOOT (0..5).
A temperature function stopped by shared power reports UNAVAILABLE /
SHUTDOWN_DEPENDENCY, and its domain maps it to the board ESTOP; it does not report
a sensor conversion fault. epoch changes on every observable transition (including
stop completion) within boot_id. At epoch/generation exhaustion, reboot to a new
boot ID before reuse. Action IDs identify accepted/latest state-changing work;
execution/status allow polling completion or confirmed failure. Zero IDs use
status INVALID and execution REJECTED to mean no retained action. One pending
mutation per function is sufficient for this revision; stop can cancel it and
replace the token, leaving the canceled historical outcome unknown.

stop_phase independently reports NONE, ACCEPTED, ACTION_COMPLETE (0..2).
verification reports UNSUPPORTED, UNKNOWN, VERIFIED, NOT_VERIFIED (0..3).
ESTOP acknowledgment, firmware output-disable completion, and physical verification
are different facts. A board can report ACTION_COMPLETE with UNSUPPORTED physical
verification (e.g. STEP/DIR without an independent stop sensor). VERIFIED is only
permitted when advertised independent evidence meets the profile's physical safe-
state definition; invalid/stale evidence becomes UNKNOWN or NOT_VERIFIED. An
aggregate board verification cannot exceed the least-confirmed affected actuator;
sensors/power effects are reported separately. Neither an OK reply nor transport
acceptance is a physical-safety assertion.

Recovery flags are RECONFIGURE, EXPLICIT_ENABLE and CLEAR_ESTOP (bits 0..2).
RECOVER clears the selected latch only after stop completion and board interlocks
permit it; it restores sensor availability independently and never enables an
actuator. Reset/recovery cannot implicitly restore actuator targets/enable. The
host must apply intended configuration if required, query completion and explicitly
enable. A sensor returning data is not permission to enable anything else.

If ESTOP interrupts communication, the host marks board/affected functions
UNKNOWN/unreachable; it cannot report stop success from an acknowledgment that
never arrived or a disconnected link. On reconnection it queries actual states
and recovery requirements before operations resume. Firmware retains safety
latches through a session reset; reboot must start with outputs disabled and
report its own actual startup/latch/interlock policy.

## Initial profiles and data contracts

Profile registry: IDs `1..7fff` are repository-coordinated, `8000..ffff` are vendor
extensions identified with vendor/product. IDs are never reused. Function identity
and profile ID/version, not a global channel kind, select a codec. These initial
profiles are **major 1, minor 0**; advertising reserved operations is prohibited.
Other typed sensors (integer/vector/binary/etc.) use separate versioned profiles.

| Profile | Operations | Metadata from DESCRIBE_FUNCTION | Successful data |
| --- | --- | --- | --- |
| 1 actuator | CONFIGURE=0, SET_TARGET=1, GET_FEEDBACK=2, ENABLE=3, DISABLE=4 | drive:u8, target_mode_bits:u32, position_unit:u16, velocity_unit:u16, effort_unit:u16, feedback_clock:u8, max_feedback_age_us:u32 (16 bytes) | target/config/enable/disable: empty; feedback: measurement metadata + position:f32, velocity:f32, fault_flags:u16 (28 bytes) |
| 2 scalar sensor | READ=0 (empty) | type:u8 (=SCALAR_F32), unit:u16, clock:u8, max_age_us:u32 (8 bytes) | measurement metadata + value:f32 (22 bytes) |
| 3 I/O | READ=0 (empty), WRITE=1 | interface:u8 (=DIGITAL or ANALOG_F32), unit:u16, clock:u8, max_age_us:u32 (8 bytes; digital uses dimensionless 0/1, analog uses f32) | read: measurement metadata + value (19/22 bytes); write: empty |

Actuator CONFIGURE v1.0 is implemented only for STEP_DIR and uses the existing
11-byte host pin/settings schema: max_pulse_rate:u32, invert_dir:u8,
enable_active_low:u8, step_pin:u8, dir_pin:u8, enable_pin:u8, pulse_width_us:u16.
Non-STEP_DIR backends must not advertise CONFIGURE until a profile version/schema
for it is defined. ENABLE/DISABLE take empty payloads. SET_TARGET mode 1/2/3 is
`mode:u8,value:f32`; COMPLEX=4 is `mode,position:f32,velocity:f32,torque:f32`.
Only advertised modes are accepted; all fields are finite and validated before
apply. Combined fields have no omission semantics or multi-device atomicity.
Feedback fault_flags are profile-defined device diagnostics; unavailable state
and safety dependency reasons belong in GET_STATUS. Target acceptance means the
firmware setpoint update completed, not that physical motion reached that target.

Measurement metadata (18 bytes):

```text
validity:u8, clock:u8, boot_id:u32, acquisition_time_us:u64, sequence:u32
```

Validity is VALID, STALE or INVALID (1..3). Values are not usable when invalid;
NaN is only permitted for invalid floating samples. Sequence counts acquisitions,
not queries; cached reads and request replay preserve sequence/timestamp. Sequence
wrap uses modulo-u32 comparison only within a boot and a bounded observation gap;
otherwise the host invalidates continuity. Clock 1 is unsigned microseconds since
boot; clock 2 is a separately synchronized microsecond domain and requires a
profile/board synchronization contract before advertising. Both have boot-scoped
timestamp mappings; reset alone does not restart the clock, reboot does. A sample
boot ID must equal IDENTIFY.boot_id. Host UTC/ROS timestamps are not assumed to
share either clock. max_age_us (max_feedback_age_us for actuators) defines the maximum usable sample age;
firmware reports STALE when exceeded. Host correlation/synchronization or local
receipt age must also enforce freshness; repeated cached replies cannot refresh
age. Incomplete/failed conversions cannot manufacture fresh values. Scalar sensor
units include dimensionless, radian, radian/sec, Celsius, volt, ampere and metre;
NATIVE requires documented vendor scaling. Unknown required units/clocks block use.

I/O write payloads are exactly a 0/1 byte or f32 in declared units. Freshness belongs
to READ replies, not write payloads. This PR provides the sensor, actuator and I/O
value/sample codecs; boards implementing I/O must serialize its full metadata
contract. Additional schemas do not change session/framing.

### Opt-in sensor-profile 1.1 streaming

The additive extension keeps revision-4 framing and its 96-byte bound. Sensor
profile major 1, minor 1 adds operations below; actuator/I/O and polling profile
versions and payloads remain unchanged. A function advertises streaming only
when its complete backend and host path satisfy the remaining scheduling,
acquisition, routing, and lifecycle gates. The current production MCU bindings
do **not** advertise streaming. Shared codecs and subscription lifecycle code
are available for integration; they do not implement acquisition or transport
scheduling.

Negotiation requires SENSOR profile 2, major 1, minor at least 1, all operation
bits 0..3, and a supported scalar-f32 schema. Unknown schemas remain unusable.
READ (operation 0) retains its existing v1.0 request/reply. New operations request
minor **1** explicitly; they cannot be sent to a minor-0 function. A newer
function must retain the selected minor-1 semantics. Older hosts never subscribe
and consequently receive no unsolicited traffic. Older firmware rejects unknown
operations/versions without side effects; no downgrade or polling fallback is
performed implicitly.

| SENSOR v1.1 operation | Request data | Successful reply data, after common prefix |
| --- | --- | --- |
| 1 SUBSCRIBE | period_us:u32, positive | active:u8, subscription_id:u32, period_us:u32 |
| 2 UNSUBSCRIBE | subscription_id:u32, nonzero | Same state; active=0 with token/period retained. |
| 3 GET_SUBSCRIPTION | empty | Same state; no mutation. |

The state is exactly nine bytes. Before creation and after reset it is all zero.
An active state requires a nonzero token and period. An inactive state retains
both after cancellation, allowing a lost cancel reply to be reconciled. A new
subscription uses the SUBSCRIBE request's message ID as its token; the full
identity is `(session_id, function_id, subscription_id)`. IDs are allocated at
dispatch by the existing coordinator and never reused within the session.

The requested period must fit the backend's configured and qualified range. It
is accepted exactly or rejected with INVALID_PAYLOAD, never silently clamped.
A new-ID SUBSCRIBE while active returns BUSY without replacing the subscription.
Canceling the current token is idempotent, including after it has stopped;
canceling an absent/different token returns UNAVAILABLE without affecting a
replacement. Rate changes require cancel and new creation. Invalid scope,
version, payload, or reply capacity cannot partially change subscription state.

Create/cancel are ordinary mutations: retry identical bytes/IDs only, then
reconcile or reset after unknown outcomes. The normal endpoint replay cache owns
exact duplicate replies; the subscription helper creates no second request-ID
allocator or replay cache. GET_SUBSCRIPTION and minor-1 READ remain available to
host sessions after an unknown mutation. A query alone does not clear generic
session uncertainty or prove historical action execution; the later coordinator
must reconcile the specific operation or deliberately reset.

Telemetry uses reserved **command kind 0x11, STREAM_SAMPLE**, firmware to host
only. The frame's session is the subscription session, its message field holds
the SUBSCRIBE token, and its function byte identifies the sensor. The token is
constant across samples and does not consume the ordinary request-ID sequence.
Even identical session/message/function numbers cannot make a sample a command
reply. The generic correlation helper rejects STREAM_SAMPLE, and firmware drops
it on its request ingress before updating session/replay state.

The first notification payload is exactly 31 bytes, without a common reply
prefix; the complete frame is 46 bytes:

```text
profile:u16=2, major:u8=1, minor:u8=1, data_type:u8=SCALAR_F32(1),
dropped_acquisitions:u32,
validity:u8, clock:u8, boot_id:u32, acquisition_time_us:u64, sequence:u32,
value:f32
```

Existing validity, finite-value, unit, clock, boot, and acquisition-sequence
semantics apply. Invalid samples may carry NaN; usable samples may not. Units
come from the negotiated sensor schema. The decoder checks frame size/CRC and
the exact profile/type layout; consumers must additionally match the live
subscription and validate boot/schema/clock/freshness. Repeated reads preserve
the original sample identity and times. Reboot or new session invalidates all
old subscription identities and clock mappings, even when token numbers repeat.

The backend must acquire independently of command dispatch and submit no more
than one notification per negotiated period. Latest-sample replacement is
allowed only before frame submission. `dropped_acquisitions` is a saturating u32
count, starting at zero for each subscription, of acquired samples omitted
before submission (including downsampling/overwrite). Acquisition-sequence gaps
also expose link/receiver loss; this counter alone does not promise losslessness.
Invalid/slow acquisition must remain observable without fabricating fresh data.

The portable subscription helper implements bounded control-state transitions
only. A sensor backend composes it with READ, resets it with the session, and
supplies period limits. It must not advertise the extension until rate-limited
acquisition, bounded buffers, reply/sample demultiplexing, reserved stop/control
capacity, and host lifetime/recovery handling are integrated and tested. No
subscription operation enables an actuator or clears an ESTOP latch.

Bulk transfer remains outside this extension and requires separately bounded
chunking, ownership, and timeout contracts. Notifications never replace GET_STATUS.

## Stacked implementation and integration gates

| Follow-up PR | Concrete implementation | Required hardware-free integration tests before migration |
| --- | --- | --- |
| H — shared host board engine/scheduler | MCU-identity cache shared by actuator/perception/I/O handles; one lock/queue/ID allocator; bounded admission, priority/deadline/fair polling; retry/unknown outcomes; complete compatibility and reconnect reconciliation | Concurrent motor and sensor callers on one MCU; shared serial/mailbox/PDO ordering; exhausted queues; lost replies/late responses; stop preemption; profile/board compatibility; one reset across reconnect; no implicit actuator enable |
| F — mixed firmware backend migration | Catalog/status/dependency handlers, bounded acquisition workers, shared resource registry with hardware staging/rollback, safety latches/watchdogs and stop evidence | Slow/failing conversions/bus timeouts do not exceed advertised dispatch/stop budget; pin/timer/ADC/bus conflicts and rollback failure; async completion polling; sensor power shutdown reasons; unsupported vs independently verified stop; reboot/reset cancels work and disables outputs |
| T — serial/EtherCAT adapter migration | Complete frame handling, serial flush/reconnect, one EtherCAT master owner, bounded mailbox budget and shared endpoint/PDO publication arbitration; revision-4 compatibility descriptor/ESI artifacts | Retained/mismatched frames rejected; management only mailbox; only approved actuator profile operations cyclic; mixed-plane contention; publication/cancellation/timeout distinction; lost ESTOP communication gives unknown; reconnection queries all affected state before resuming |

The existing board/comm separation plan describes migration order; H/F/T are
explicit responsibility slices of those stacked changes, not implementations
claimed by this PR. No hardware migration may land before its corresponding
integration gate. New device profiles and optional streaming/bulk services may
follow independently.

This PR's `joshua_wire_mixed_device_test` executes the real codec/session/endpoint
against a twelve-function fake MCU and shared fake host/transport coordinator.
It covers multifunction/unknown-profile discovery, generation invalidation,
interleaved actuator/sensor traffic, slow/failing/cached/stale acquisition, dropped
response retries across two transport paths, unknown side effects, pin/PWM timer
conflicts, stop acknowledgment/completion, dependency state, recovery, reboot,
reconnect and bounded scheduling admission. The scheduling/acquisition portions
are fixtures, not evidence of production thread/deadline guarantees; H/F/T must
supply those integration tests. Golden core/profile payload and frame tests
cover exact byte layouts, CRC, limits, malformed values, IDs and JW1 preservation.

## Opt-in peripheral profile 4, version 1.0

Profile 4 is separate from timestamped scalar I/O profile 3. It exposes configured
pin/bus operations, without encoding them as actuator targets. Functions 192..199
in the explicit Teensy/ESP32 peripheral images are eight dynamically configured
slots. DESCRIBE_FUNCTION schema is exactly `50 01 00 3e 20 32` (hex): signature,
major/minor, kind bitmask, maximum transfer bytes 32, maximum I2C timeout field
50 ms. Hosts check the descriptor, operation mask and complete schema before
applying any peripheral settings. Core revision 4 and frame limits are unchanged.

All integers below are little-endian. CONFIGURE=0 has exactly 18 bytes:
`kind:u8, bus:u8, pins[4]:u8, value0:u32, value1:u32, timeout_ms:u16,
flags:u8, reserved:u8=0`. Unused pins must be 255; used pins are distinct native
firmware IDs. Kinds and ordered pin roles are:

| Kind | Pins | value0 | value1 |
| --- | --- | --- | --- |
| PWM=1 | output | frequency Hz | initial normalized duty ×65535 |
| SPI=2 | clock, MOSI, MISO, CS | speed Hz | mode 0..3 |
| I2C=3 | SDA, SCL | frequency Hz | unreserved 7-bit address |
| UART=4 | TX, RX | baud (9600..4000000) | zero |
| DIGITAL=5 | input/output | zero | zero |

Only I2C uses timeout_ms. Only DIGITAL uses flags: bit0 output, bit1 active-low,
bit2 initial logical value, bit3 shutdown logical value, bits4..5 bias (0 as-is,
1 disabled, 2 pull-up, 3 pull-down); bits6..7 are zero. Input values cannot set
initial/shutdown bits. MCU inputs require an explicit supported bias; preserving
an unknown previous pull is unsupported. Outputs omit bias. UART0, ESP32 boot
straps/flash, input-only output routes, and uncataloged pins are rejected.

TRANSFER=1 data is `kind:u8, write_count:u8, read_count:u8, write_bytes`.
SPI is full duplex, counts equal in 1..32. I2C combined counts total 1..32 and uses
a repeated start. UART uses either write or immediate nonblocking read, total
1..32; a read may return fewer bytes, including zero. Successful data is
`read_count:u8, bytes`; SPI/I2C counts must exactly match the requested read count.
UART write completion means accepted into its native TX buffer, not delivery.

READ=2 is digital only, empty request and one logical 0/1 reply. WRITE=3 is a
logical 0/1 byte for digital output or a normalized u16 duty for PWM. ENABLE=4
and DISABLE=5 are PWM only and have empty requests/replies. RELEASE=6 releases a
configured slot and its claims, with empty request/reply. CONFIGURE and WRITE
success echo their exact request data. The host session checks these semantics
before accepting another mutation; malformed success retains exact-byte retry
and unresolved-outcome gating. Bus reads consume external state and remain
mutation-classified. No automatic new action retries follow a transport failure.

Configuration preflights shared pin/timer/bus claims before native setup. A slot
must RELEASE before reconfiguration. PWM starts disabled; all PWM slots use one
frequency to protect native shared timers. The ESP32 reference uses 12-bit LEDC
resolution; the 80 MHz clock bounds its admitted frequency to 19,531 Hz. I2C shared buses require identical
routes, clock and timeout, with exclusive target addresses. SPI shares only an
identical clock/MOSI/MISO route; endpoints have exclusive CS. UART ports are
exclusive. Bus errors after an attempted operation fault the whole runtime,
return UNKNOWN and stop/release all outputs. Exact retries replay the cached
outcome without another transfer. Reset/ESTOP/fault use the existing shared safety
callback; digital shutdown levels and PWM disable precede bus release. Retained
host handles become terminal at teardown. Recovery never enables outputs.

The opt-in Arduino images are synchronous peripheral **reference candidates**.
They use the native vendor bus drivers, reject peripheral configuration/release
and bus transfers while any STEP/DIR channel is enabled, and advertise a
conservative 200000 us software admission budget. Configure a response timeout
above that budget (examples use 500 ms). PWM runs in hardware independently.
ESP32 I2C requests timeout 1..5 ms. Teensy Wire has fixed 50 ms phase timeouts and
an idle wait; only timeout_ms=50 and clocks 100/400 kHz are admitted. Combined
transactions can include multiple phases. This field is not a wall-clock bound.

These reference artifacts do not establish the hard dispatch/stop qualification
required by the integration gates above. Native-driver stalls cannot be preempted
by serial ESTOP, and the default serial communication-loss watchdog is absent.
Physical timing, faults, waveform/loopback, electrical loading, and pinmux
qualification remain required before robot deployment. An asynchronous native
bus implementation is needed for simultaneous bus work and software STEP/DIR
motion. Default and mixed-scalar images do not advertise profile 4.
