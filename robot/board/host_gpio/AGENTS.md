# Host GPIO and software STEP/DIR

Follow the repository [instructions](../../../AGENTS.md). The [API and operator
guide](README.md) owns configuration examples, wiring and qualification status.

`HostGpioBoard` owns exclusive GPIO requests, cooperative pin reservations and
the lifetime of every host channel. Motor STEP, direction and enable pins are
private to their channel; `OpenDigitalPin` must not expose those handles.
Board teardown stops all axes and joins the shared worker,
then releases pins and peripherals. Retained channels cannot revive closed pins.

`HostStepDirPulse` owns position-target, direction and pulse-phase state. It
emits at most one edge per service call, measures holds after completed writes,
and never catches up with bursts. The board owns one shared scheduler.
It serializes commands and services each axis once per pass. GPIO errors and observed lateness latch a
fault, attempt inactive enable before STEP-low, and report a process failure
through the shared runtime. Stop requests cannot preempt a kernel GPIO call.

Physical pulse widths, direction hold/setup and I/O lateness use local
`std::chrono::steady_clock` elapsed time. These signal constraints must finish
or stop independently of RobotTime pauses, jumps or read failures. They are not
robot timestamps; the channel never publishes that local elapsed clock. Keep
trajectory time and command conversion in their existing ROS and motor owners.
Use controlled elapsed clocks to test early, late, paused, backward and failed
clock observations, as well as time spent inside GPIO writes.

The worker sleeps until a short interval before each signal deadline, then
spins within a 250-us window with the state mutex released. Commands can still
change state and stop requests interrupt that wait. At high pulse rates a
board can consume one CPU core. Multiple axes share the GPIO I/O budget and require scheduling
qualification. Idle channels wait for commands without polling.

This explicit software mode accepts the ESP32 example's 4000-pulse/s ceiling
and 20-us minimum HIGH/LOW holds. It is not a deterministic or physically
qualified pulse engine. Do not present its
lateness threshold as a physical stop deadline. Qualification still needs
waveforms, counted pulses, pinmux, electrical compatibility and stop measurements
on each board. No new firmware or communication-loss watchdog is involved.

Run the `host_step_dir_test`, `host_gpio_board_test`, pin-resource and config
validation tests in Docker, then the root task-service checks. Builds and tests
use fake GPIO; physical execution remains operator controlled.
