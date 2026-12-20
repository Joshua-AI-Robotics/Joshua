# Trace a simulated SO-100 arm from preset to playback

What happens when you double `speed`? You'll check a modified preset, catch
a mistake, then follow the setting into the code that moves the simulated arm.
Only the optional viewer starts MuJoCo.

Use **one Bash shell at the checkout root** on x86_64 Ubuntu 22.04 or 24.04
with Docker Engine and Compose v2 working. No GPU, display, robot, or agent
is needed for the checks. If the Jazzy image is missing, build it first.

```bash
docker compose build joshua-u24
```

## 1. Read the preset and make a copy

```bash
original=config/config_preset/so100/sim_passive.pbtxt
cat "$original"
scratch_dir=$(mktemp -d ./onboarding.XXXXXXXX)
practice="${scratch_dir:?}/practice.pbtxt"
cp "$original" "$practice"
printf 'Practice file: %s\n' "$practice"
```

In the [preset](../../../../config/config_preset/so100/sim_passive.pbtxt),
`MODE_SIMULATION` selects the simulator. Within it, `MODE_PASSIVE` plays a
recording. Find the scene XML in `model_path` and the motion CSV in
`trajectory_path`. This preset declares no real devices.

## 2. Predict the effect

The [CSV](../../../../simulation/models/so_arm100/trajectories/example_trajectory.csv)
has one column per actuator. If the player starts at data row 0, which three
rows do you expect it to use first at `speed: 2.0`?

```bash
sed -i 's/speed: 1\.0$/speed: 2.0/' "$practice"
grep -H 'speed:' "$original" "$practice"
```

Check that the original still says `1.0` and only the copy says `2.0`.

## 3. Validate the copy

Define this function once. It mounts your scratch directory read-only at
`/example` and runs the validator in place of the usual test suite.

```bash
validate_practice() {
  docker compose run --rm -T -e ENABLE_MOCK_SERIAL_PORTS=false \
    -v "$PWD/$scratch_dir:/example:ro" test-u24 bazel run \
    --config=u24 --config=x86-base \
    --@rules_python//python/config_settings:python_version=3.12 \
    //config:joshua_validate_config -- --config /example/practice.pbtxt
}
validate_practice
```

Read the JSON after the build output. **Check `config_path` first** on every
run. It must be `/example/practice.pbtxt` and `scope` must be `config_integrity`.
Compare each result with the corresponding row below.

| Check | `stage` | `result` | `status_code` |
| --- | --- | --- | --- |
| Edited copy | `integrity` | `valid` | `OK` |
| Typo below | `load` | `invalid` | `INVALID_ARGUMENT` |
| Repaired copy | `integrity` | `valid` | `OK` |

## 4. Catch and repair a typo

Misspell the field in the same file. The `if` keeps Bash running even with
`set -e` so you can repair the copy and clean up.

```bash
sed -i 's/speed:/speeed:/' "$practice"
if validate_practice; then
  printf 'Unexpected success for the misspelled field\n' >&2
else
  printf 'Validator exit %s\n' "$?"
fi
```

Expect exit 1 **and** JSON matching the path, scope, and “Typo below” row
in step 3. Docker can also exit 1 without a validator report.
Use the line and column in `message` to find `speeed`. If you got `OK`,
run `grep -n speeed "$practice"` and check the mount and `config_path`.
Repair the spelling and confirm the last row of the table.

```bash
sed -i 's/speeed:/speed:/' "$practice"
validate_practice
```

The [validator](../../../../config/AGENTS.md#validate-config-integrity-without-launching-joshua)
parsed the preset and checked its configuration rules. It didn't open the
trajectory or measure playback.

## 5. Follow the setting into MuJoCo

1. [`joshua_main.cc`](../../../../launcher/joshua_main.cc) initializes
   `NodeManager` and calls [`RunSimulation`](../../../../launcher/simulation_launcher.cc)
   for `MODE_SIMULATION`. The manager passes the same config path to the simulator.
2. [`simulation/main.py`](../../../../simulation/main.py) uses MuJoCo by
   default. For `MODE_PASSIVE`, it calls `passive.run(engine, config.passive)`.
3. [`passive.py`](../../../../simulation/mujoco/modes/passive.py) skips the CSV
   header, writes the current row into the actuator controls, and advances
   the row index by `int(speed)` each physics step. For positive speeds,
   `int` drops the fractional part.

At `1.0` the first rows are **0, 1, 2**. At `2.0` they're **0, 2, 4**.
Skipping rows doesn't guarantee twice the motion speed in wall-clock time.

**Exercise.** Without editing the file, predict the first three row indices
at `1.5`. Check your answer against the `step = min(...)` line in `passive.py`.

## Optional viewer

Skip this unless you want to watch playback and the container has a working
display and OpenGL. Check the [host requirements](../../../GETTING_STARTED.md#gpu-and-cpu-modes).
Run `cat "$practice"` again. Proceed only if this is the repaired passive
simulation above with no serial ports, camera devices, network interfaces,
or other real endpoints. Simulation mode alone doesn't rule out hardware.

The launcher sees the same copy under `/workspace`. On CPU-only hosts, add
`-f docker-compose.yml -f docker-compose.cpu.yml` immediately after
`docker compose` in this command.

```bash
CONFIG="/workspace/${practice#./}" docker compose run --rm run-u24
```

Look for `MODE_PASSIVE` and the trajectory dimensions in the log.
Close the viewer to exit.

## Clean up

```bash
rm -- "${scratch_dir:?}/practice.pbtxt"
rmdir -- "$scratch_dir"
unset -f validate_practice
unset original scratch_dir practice
```
