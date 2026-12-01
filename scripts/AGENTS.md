# Setup and build scripts

Follow the root [instructions](../AGENTS.md) and
[coding guidelines](../AGENTS.md#coding-guidelines). These rules also apply to
child directories unless they add more-specific guidance.

## Architecture contract

Scripts own host setup, task orchestration and artifact preparation; Dockerfiles
own dependencies, Compose owns services, and the shared entrypoint owns ROS setup.
Reuse these paths. Keep `test-u22`/`test-u24` Bazel configs and Python versions
aligned; tests need no GPU/devices. Inherited privileged mode and host `/dev`
mounts remain an isolation gap, not permission to add device access. Require
explicit launcher configs and separate preparation, MCP connection and authorized
robot launch. Public entrypoints are Compose services; Makefile is shorthand.

## Verification

Run `bash -n` and affected Python/CLI tests; use `docker_entrypoints_test.sh` and
render Compose for service/entrypoint changes. Use temporary artifacts, child
processes, fake transports or PTYs; never flash firmware for verification.

## `joshua_mcp.sh`

`setup` checks prerequisites, prepares, registers clients and verifies inspection
while preserving installations/policies. See [MCP setup](../docs/MCP_SETUP.md).
For iteration: `prepare`, `check`, client stdio command `serve`; `doctor` diagnoses
without installation. Default Humble; `--stack u24` selects Jazzy and
`--config-root` selects the inspected workspace directory.

Camera opt-in: `serve --ros-config <relative-preset> --camera-id sensor:<name>
--runtime-container <container>`. Generic topic inspection:
`serve --ros-inspection --runtime-container <container>`; both may coexist.
The already-running runtime needs its own non-host network namespace and shareable
IPC. Pin its ID/domain; never start/reconfigure it. See [camera setup](../docs/MCP_SETUP.md#optional-camera-images)
and [topic contract](../tools/mcp/AGENTS.md#live-ros-topic-inspection).

[MCP Compose](../docker-compose.mcp.yml) uses CPU-only images without privilege,
host networking or device mounts. Preparation retains complete helpers/runfiles
under ignored `dist/mcp/`; serving pins the image, local daemon and generation,
without rebuilding. Failed preparation preserves the active generation. Reprepare
and reconnect after source changes, including to enable newly added helpers.
`storage_unwritable` reports exact blocking paths: review/repair only those paths
with their owner. The launcher never changes permissions/ownership automatically;
MCP caches stay outside Docker build contexts. ROS/Bazel remain in Docker.

## Serial qualification

`python3 scripts/qualify_serial.py --output <new-evidence-directory> --runs 10`
builds mixed Teensy firmware without flashing and repeats hardware-free
mixed/serial/coordinator tests on both stacks. It records source/artifact hashes,
PlatformIO dependencies, logs and XML outside the repository. Docker is the host
build dependency; the host script uses stdlib. Evidence is software-only;
[physical qualification](../docs/SERIAL_COMM_QUALIFICATION.md) remains separate.

## `setup.sh`

`sudo ./scripts/setup.sh` checks/installs Docker Engine, Compose v2, buildx, Docker
group membership and NVIDIA Container Toolkit; it requires an existing NVIDIA
driver. Use `--cpu` without GPU support. Runtime dependencies, ROS, Bazel and Python
packages stay in images; host CUDA is not installed. Verify GPU access with
`docker compose run --rm joshua-u22 nvidia-smi`; CPU shells use the CPU Compose
override.

Setup adds the invoking user to `ptp` and installs `/etc/udev/rules.d/99-joshua-ptp.rules`
for read access (`0640`) to existing/future `/dev/ptp*`; no clock is required.
Log in again after membership changes. RobotTime reads the PHC directly without a
UTC-offset setting and falls back to system UTC if unavailable; see its
[clock contract](../docs/ROBOT_TIME.md#configuration-and-time-domains).

## `container_build.sh`

`build-<os>-<cpu>` services use Bazel/cquery to copy artifacts into `dist/` and fix
mounted-workspace ownership. Example:
`TARGET=//launcher:joshua_main_pkg docker compose run --rm build-u22-x86`;
use `build-u24-arm64` for Jazzy/ARM64.

## Development helpers

[docker/entrypoint.sh](../docker/entrypoint.sh) sources ROS, optionally creates mock
serial ports (`ENABLE_MOCK_SERIAL_PORTS=true`), then runs the command.
`create_mock_serial_ports.sh` uses socat PTYs for `/dev/ttyACM0`, `/dev/ttyACM1`,
`/dev/ttyUSB0` inside Docker.

`pybricks_spike_bridge.py` is manually deployed hub-side testing via Pybricks;
host BLE/motor tooling lives in [tools/pybricks](../tools/AGENTS.md). No Joshua board
or launcher path reaches SPIKE. `spike_wave_publisher.py` is a Docker ROS test
publisher; use `--topic spike/motor_A/command --hz 20` through the dev service.
Real hub deployment/motion still follows root hardware authorization.
