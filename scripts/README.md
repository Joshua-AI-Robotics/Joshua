# Scripts

Joshua's public entrypoints are Docker Compose services from the repo root. The Makefile provides optional shorthand.

## `setup.sh`

`python3 scripts/qualify_serial.py --output /tmp/joshua-serial-evidence --runs 10`
builds the mixed Teensy artifact without flashing and repeats the hardware-free
mixed/serial/coordinator tests on both supported stacks. It freezes source and
artifact hashes, PlatformIO dependencies, command logs and XML evidence in a new
directory outside the repository. Docker is the only host build dependency;
the host script uses Python's standard library. The report labels all evidence
software-only and leaves physical qualification open. See
[the qualification procedure](../docs/SERIAL_COMM_QUALIFICATION.md).

Host bootstrap for Docker tooling and PTP device access:

```bash
sudo ./scripts/setup.sh
```

It installs/checks Docker Engine, Docker Compose v2, buildx, docker group membership, and NVIDIA Container Toolkit.

It also creates a `ptp` group, adds the invoking sudo user, and installs
`/etc/udev/rules.d/99-joshua-ptp.rules` to grant group read access (`0640`) to
`/dev/ptp*`. The rule applies to existing and future clocks; no PTP device is
required during setup. Log out and back in after new group membership.

PTP setup grants device access; RobotTime reads the PHC directly without a UTC-offset setting and falls back to system UTC if unavailable. See [RobotTime](../docs/ROBOT_TIME.md#configuration-and-time-domains). The bootstrap requires an existing NVIDIA driver, but does not install the host CUDA toolkit, ROS2, Bazel, Python packages, OpenCV, CuDNN, or project runtime dependencies.

Verify the default GPU-enabled developer shell:

```bash
sudo ./scripts/setup.sh
docker compose run --rm joshua-u22 nvidia-smi
```

For CPU-only development:

```bash
sudo ./scripts/setup.sh --cpu
docker compose -f docker-compose.yml -f docker-compose.cpu.yml \
  run --rm joshua-u22
```

Default setup validates the host NVIDIA driver, installs NVIDIA Container Toolkit, and configures Docker. CUDA-enabled Python dependencies stay inside model environments.

## `container_build.sh`

Internal script used by the `build-<os>-<cpu>` Compose services. It runs `bazel build`, finds output artifacts with `bazel cquery`, copies them to `dist/`, and fixes ownership for the mounted workspace.

```bash
TARGET=//launcher:joshua_main_pkg docker compose run --rm build-u22-x86
TARGET=//launcher:joshua_main_pkg docker compose run --rm build-u24-arm64
```

For a stepper trajectory deployment, `//launcher:joshua_stepper_pkg` packages the
same launcher source with the actuator subscriber and trajectory publisher. It
does not pull in model environments. Select this target with `build-u22-arm64`
or `build-u24-arm64`; the resulting executable is `joshua_stepper`. The target
uses the existing board and driver factories, including explicitly configured
[host software STEP/DIR](../robot/board/host_gpio/README.md#software-stepdir-bench-mode).
The standard archive still requires the
matching ROS installation and system runtime libraries on the target machine.

## Development Helpers

The container entrypoint ([docker/entrypoint.sh](../docker/entrypoint.sh), baked into the images) sources the ROS2 environment for every container command, creates mock serial ports when `ENABLE_MOCK_SERIAL_PORTS=true`, then starts the requested command or shell.

`create_mock_serial_ports.sh` creates PTY pairs with `socat` that emulate `/dev/ttyACM0`, `/dev/ttyACM1`, and `/dev/ttyUSB0`. Use it from inside the relevant Docker service when testing without physical serial devices.

`pybricks_spike_bridge.py` runs on a LEGO SPIKE Prime hub and bridges line-based motor commands over stdin/stdout. Deploy it via the Pybricks app or `pybricksdev`. The host-side driver that drove it now lives in [tools/pybricks/](../tools/README.md); Joshua has no board type for a SPIKE hub, so the launcher cannot reach one. This script is kept for manual hub-side testing.

`spike_wave_publisher.py` is a ROS2 test publisher. Run it through Docker:

```bash
docker compose run --rm joshua-u22 python3 scripts/spike_wave_publisher.py --topic spike/motor_A/command --hz 20
```
